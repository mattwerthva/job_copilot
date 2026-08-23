"""Folder → opportunity: parsing the name, learning the mapping, proposing it.

The bug this closes is in this database's history: two employers each ended up
with TWO opportunities holding half a conversation each, a week apart, because
nothing remembered where the previous note from that folder had been filed.
"""

import os

from tests.conftest import TEST_DATABASE_URL

os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import pytest  # noqa: E402

from app import db_migrate, models  # noqa: E402
from app.db import get_conn  # noqa: E402
from app.foldername import FolderNameParts, parse_folder_name  # noqa: E402
from app.models import OpportunityCreate  # noqa: E402
from app.services import notes as notes_service  # noqa: E402
from app.services import opportunities as svc  # noqa: E402

_TABLES = (
    "status_changes",
    "notes",
    "opportunity_contacts",
    "contacts",
    "opportunities",
    "companies",
)


@pytest.fixture(scope="session", autouse=True)
def _test_db() -> None:
    db_migrate.reset()


@pytest.fixture(autouse=True)
def _clean_tables():
    with get_conn() as conn:
        conn.execute(f"TRUNCATE TABLE {', '.join(_TABLES)} RESTART IDENTITY CASCADE")
    yield


# ── parsing the folder name ─────────────────────────────────────────────────


def test_two_part_name_is_company_and_poc():
    assert parse_folder_name("Globex - Sam Ortiz") == FolderNameParts(
        company="Globex", poc_name="Sam Ortiz"
    )


def test_the_middle_segment_is_a_role_not_part_of_the_name():
    """13 of the 34 real folder names carry a role in the middle. "Everything
    after the first dash is the POC" would invent 13 people called things like
    "Sr BE SWE - Dana Whitfield"."""
    assert parse_folder_name("Globex - Sr BE SWE - Dana Whitfield") == FolderNameParts(
        company="Globex", job_title="Sr BE SWE", poc_name="Dana Whitfield"
    )


def test_en_dashes_separate_too():
    """Five real folders use –, which is what a Mac types around a hyphen.
    Failing on them would silently drop a seventh of the corpus."""
    assert parse_folder_name("Globex – Sr SE – Riley Chen") == FolderNameParts(
        company="Globex", job_title="Sr SE", poc_name="Riley Chen"
    )


def test_a_single_segment_is_a_company_with_no_poc():
    """Catch-all folders exist and are legitimate. No POC is the honest answer,
    not a parse failure."""
    assert parse_folder_name("Jobs Low Interest") == FolderNameParts(company="Jobs Low Interest")


def test_placeholder_segments_are_dropped():
    """TBD appears as a role in three real folders and as a company in one. Same
    meaning as everywhere else in this app: absence, not a value."""
    assert parse_folder_name("Globex – TBD – Alex Moreau") == FolderNameParts(
        company="Globex", poc_name="Alex Moreau"
    )
    assert parse_folder_name("tbd - Jordan Ellis") == FolderNameParts(poc_name="Jordan Ellis")


def test_a_company_name_containing_a_slash_survives():
    parsed = parse_folder_name("Contoso / Helix - Sr SE - Sam Ortiz")
    assert parsed.company == "Contoso / Helix"
    assert parsed.poc_name == "Sam Ortiz"


def test_an_empty_name_parses_to_nothing():
    assert parse_folder_name(None) == FolderNameParts()
    assert parse_folder_name("   ") == FolderNameParts()


# ── learning the mapping ────────────────────────────────────────────────────


def _inbox_note(folder_id: str | None, folder_name: str | None = None, title="Call") -> int:
    note = notes_service.create_note(
        None,
        models.NoteCreate(
            title=title,
            source=models.Source.GRANOLA,
            external_id=f"not_{title}_{folder_id}",
            external_folder_id=folder_id,
            external_folder_name=folder_name,
        ),
    )
    return note.id


def test_attaching_a_note_teaches_the_opportunity_its_folder():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    note_id = _inbox_note("fol_1", "Globex - Sam Ortiz")

    notes_service.attach_note(note_id, models.NoteAttachRequest(opportunity_id=opp.id))

    with get_conn() as conn:
        stored = conn.execute(
            "SELECT external_folder_id FROM opportunities WHERE id = %s", (opp.id,)
        ).fetchone()
    assert stored["external_folder_id"] == "fol_1"


def test_the_next_note_from_that_folder_is_proposed_there():
    """The whole point: the second note in a thread finds its way home instead
    of prompting a duplicate opportunity."""
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex", poc_name="Sam Ortiz"))
    first = _inbox_note("fol_1", "Globex - Sam Ortiz", title="screen")
    notes_service.attach_note(first, models.NoteAttachRequest(opportunity_id=opp.id))

    _inbox_note("fol_1", "Globex - Sam Ortiz", title="interview")
    item = notes_service.list_inbox()[0]

    assert [m.opportunity_id for m in item.folder_matches] == [opp.id]
    assert "Globex" in item.folder_matches[0].label
    assert "Sam Ortiz" in item.folder_matches[0].label


def test_a_folder_rename_does_not_break_the_mapping():
    """The id is the identity; the name is a cached label. Renaming a folder in
    Granola — exactly what happens when `tbd - X` becomes a real employer — must
    not lose the learned home."""
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    first = _inbox_note("fol_1", "tbd - Sam Ortiz", title="screen")
    notes_service.attach_note(first, models.NoteAttachRequest(opportunity_id=opp.id))

    _inbox_note("fol_1", "Globex - Sr SE - Sam Ortiz", title="interview")  # renamed upstream
    item = notes_service.list_inbox()[0]

    assert [m.opportunity_id for m in item.folder_matches] == [opp.id]


def test_one_folder_can_propose_several_opportunities():
    """Folder → opportunity is NOT 1:1. A real catch-all folder in this pipeline
    holds three separate roles, so the proposal is a list."""
    a = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    b = svc.create_opportunity(OpportunityCreate(company_name="Initech"))
    for opp in (a, b):
        note_id = _inbox_note("fol_bucket", "Jobs Low Interest", title=f"call-{opp.id}")
        notes_service.attach_note(note_id, models.NoteAttachRequest(opportunity_id=opp.id))

    _inbox_note("fol_bucket", "Jobs Low Interest", title="third")
    item = notes_service.list_inbox()[0]

    assert {m.opportunity_id for m in item.folder_matches} == {a.id, b.id}


def test_learning_never_overwrites_an_existing_folder():
    """An opportunity that already remembers a folder is not re-pointed by a note
    from a different one — that is a deliberate exception, not a correction."""
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    first = _inbox_note("fol_1", "Globex - Sam Ortiz", title="a")
    notes_service.attach_note(first, models.NoteAttachRequest(opportunity_id=opp.id))

    other = _inbox_note("fol_2", "Globex - Riley Chen", title="b")
    notes_service.attach_note(other, models.NoteAttachRequest(opportunity_id=opp.id))

    with get_conn() as conn:
        stored = conn.execute(
            "SELECT external_folder_id FROM opportunities WHERE id = %s", (opp.id,)
        ).fetchone()
    assert stored["external_folder_id"] == "fol_1"


def test_a_note_with_no_folder_teaches_nothing():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    note_id = _inbox_note(None, None)

    notes_service.attach_note(note_id, models.NoteAttachRequest(opportunity_id=opp.id))

    with get_conn() as conn:
        stored = conn.execute(
            "SELECT external_folder_id FROM opportunities WHERE id = %s", (opp.id,)
        ).fetchone()
    assert stored["external_folder_id"] is None


# ── proposing a NEW opportunity ─────────────────────────────────────────────


def test_an_unknown_folder_prefills_a_create_new_form():
    _inbox_note("fol_new", "Globex - Sr BE SWE - Dana Whitfield")

    item = notes_service.list_inbox()[0]

    assert item.folder_matches == []
    assert item.folder_prefill is not None
    assert item.folder_prefill.company_name == "Globex"
    assert item.folder_prefill.job_title == "Sr BE SWE"
    assert item.folder_prefill.poc_name == "Dana Whitfield"


def test_a_note_without_a_folder_name_has_no_prefill():
    _inbox_note("fol_x", None)

    assert notes_service.list_inbox()[0].folder_prefill is None


def test_attaching_still_requires_a_human(monkeypatch):
    """Propose, never auto-attach. An exact folder match is high confidence, but
    attaching is expensive to undo — the inbox item stays unassigned until the
    human clicks (PRD §7C)."""
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    first = _inbox_note("fol_1", "Globex - Sam Ortiz", title="a")
    notes_service.attach_note(first, models.NoteAttachRequest(opportunity_id=opp.id))

    second = _inbox_note("fol_1", "Globex - Sam Ortiz", title="b")

    still_unassigned = [item.id for item in notes_service.list_inbox()]
    assert second in still_unassigned
    assert notes_service.get_note(second).opportunity_id is None

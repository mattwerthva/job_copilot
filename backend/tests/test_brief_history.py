"""Tests for `app.services.brief_history` — stored briefs and their staleness.

Against the test database; no model. The property that matters is the one that
answers Phase C's objection to storing briefs at all: a stored brief knows what
it was built from, and reading it back says what has changed since — counting
real changes to the text the model saw, and nothing else.

The fictional cast only (`CLAUDE.md`).
"""

from collections.abc import Iterator

import psycopg
import pytest

from app import db
from app.enums import BriefStatus
from app.services import brief, brief_history
from tests.conftest import TEST_DATABASE_URL
from tests.test_brief import _at, _company, _note, _opportunity


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, "
            "status_changes, briefs RESTART IDENTITY CASCADE"
        )
    yield


USAGE = {
    "model": "claude-opus-5",
    "input_tokens": 1_200,
    "output_tokens": 800,
    "cache_read_input_tokens": 9_000,
    "cache_creation_input_tokens": 0,
}


def _write_brief(opp: int, text: str = "Prep for Acme.", status=BriefStatus.COMPLETED) -> int:
    ctx = brief.assemble(opp)
    assert ctx is not None
    brief_id = brief_history.open_brief(ctx, 4_000)
    brief_history.finish_brief(brief_id, status, text, USAGE if status == "completed" else None)
    return brief_id


def _acme() -> tuple[int, int, int]:
    opp = _opportunity(_company("Acme"))
    first = _note(opp, "Recruiter screen", summary="Sam Ortiz: remote, Go.", occurred_at=_at(1))
    second = _note(opp, "Hiring manager", transcript="Dana Whitfield: ...", occurred_at=_at(8))
    return opp, first, second


def _email(opp: int) -> None:
    db.execute("INSERT INTO emails (opportunity_id, subject) VALUES (%s, %s)", (opp, "Next round"))


def test_a_brief_round_trips_with_what_it_read_and_what_it_cost() -> None:
    opp, _, _ = _acme()
    _email(opp)
    _write_brief(opp, "Prep for Acme.")

    [stored] = brief_history.list_briefs(opp)
    assert stored.status == "completed"
    assert stored.text == "Prep for Acme."
    assert (stored.notes_read, stored.emails_read) == (2, 1)
    assert stored.estimated_tokens == 4_000
    assert stored.cache_read_input_tokens == 9_000
    assert stored.finished_at is not None
    assert stored.changes_since.total == 0


def test_staleness_counts_added_changed_and_removed_notes_and_new_emails() -> None:
    opp, first, second = _acme()
    _write_brief(opp)

    _note(opp, "Panel", summary="Riley Chen, Alex Moreau.", occurred_at=_at(15))
    db.execute("UPDATE notes SET ai_summary = 'Sam Ortiz: hybrid now.' WHERE id = %s", (first,))
    db.execute("UPDATE notes SET dismissed_at = now() WHERE id = %s", (second,))
    _email(opp)

    changes = brief_history.list_briefs(opp)[0].changes_since
    assert (changes.notes_added, changes.notes_changed, changes.notes_removed) == (1, 1, 1)
    assert changes.emails_added == 1


def test_bookkeeping_writes_to_a_note_are_not_staleness() -> None:
    """THE reason for content fingerprints over `updated_at`: the worker stamps
    every note it embeds or extracts, and the sync stamps its badge. None of
    that changes a word the brief read."""
    opp, first, _ = _acme()
    _write_brief(opp)

    db.execute(
        "UPDATE notes SET embedded_at = now(), extracted_at = now(), sync_status = 'new' "
        "WHERE id = %s",
        (first,),
    )

    assert brief_history.list_briefs(opp)[0].changes_since.total == 0


def test_a_note_moved_to_another_opportunity_counts_as_removed() -> None:
    opp, first, _ = _acme()
    other = _opportunity(_company("Globex"))
    _write_brief(opp)

    db.execute("UPDATE notes SET opportunity_id = %s WHERE id = %s", (other, first))

    assert brief_history.list_briefs(opp)[0].changes_since.notes_removed == 1


def test_newest_first_failures_included_and_scoped_to_the_opportunity() -> None:
    opp, _, _ = _acme()
    other = _opportunity(_company("Globex"))
    _note(other, "Intro", summary="Jordan Ellis.", occurred_at=_at(2))
    old = _write_brief(opp, "older")
    failed = _write_brief(opp, "half", status=BriefStatus.ERROR)
    _write_brief(other, "not this one")

    listed = brief_history.list_briefs(opp)
    assert [b.id for b in listed] == [failed, old]
    assert listed[0].status == "error"
    assert listed[0].text == "half", "partial text is kept on a failure"
    assert listed[0].model is None


def test_an_opportunity_with_no_briefs_lists_nothing() -> None:
    opp, _, _ = _acme()
    assert brief_history.list_briefs(opp) == []

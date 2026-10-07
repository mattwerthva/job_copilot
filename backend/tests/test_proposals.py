"""Tests for `app.services.proposals` and `app.routers.proposals`.  OWNER: Phase B, Commit 2.

Runs against the dedicated test database, never the dev one — see `conftest.py`.

NO NETWORK. Most tests here build an `ExtractionResult` by hand, because the
thing under test is what happens to a verified field AFTER extraction, and
Commit 1's tests already prove the extraction half. The two that exercise the
whole loop inject an `httpx2.MockTransport`, so the real SDK parses a canned
wire response — same rule the rest of the suite follows.

The four claims `phase_b_plan.md` Commit 2 asks for are each a test below:

  * accepting writes THROUGH the service layer      (not an UPDATE statement)
  * rejecting is remembered                          (re-extraction rule 1)
  * a populated column produces a CHANGE proposal    (re-extraction rule 2)
  * the prompt version is what triggers re-work      (re-extraction rule 3)
"""

import json
import os
import random

from tests.conftest import TEST_DATABASE_URL  # single source of truth

os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import httpx2  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()
assert get_settings().database_url == TEST_DATABASE_URL, (
    "refusing to run proposal tests against a non-test database"
)

from pathlib import Path  # noqa: E402

from app import db_migrate  # noqa: E402
from app.db import get_conn, query_one  # noqa: E402
from app.enums import (  # noqa: E402
    ExtractableField,
    Kind,
    ProposalSkipReason,
    ProposalStatus,
    ProposalTarget,
    Source,
)
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    ExtractedField,
    ExtractionResult,
    NoteCreate,
    OpportunityCreate,
    OpportunityUpdate,
)
from app.services import notes as notes_svc  # noqa: E402
from app.services import opportunities as opp_svc  # noqa: E402
from app.services import proposals as svc  # noqa: E402

client = TestClient(app)

_TABLES = (
    "field_proposals",
    "sync_state",
    "status_changes",
    "emails",
    "notes",
    "opportunity_contacts",
    "contacts",
    "opportunities",
    "companies",
)


@pytest.fixture(scope="session", autouse=True)
def _test_db():
    db_migrate.reset()
    yield


@pytest.fixture(autouse=True)
def _clean_tables():
    with get_conn() as conn:
        conn.execute(f"TRUNCATE TABLE {', '.join(_TABLES)} RESTART IDENTITY CASCADE")
    yield


# ── fixture builders ─────────────────────────────────────────────────────────


def _opportunity(**overrides) -> int:
    payload = {"company_name": "Northwind"} | overrides
    return opp_svc.create_opportunity(OpportunityCreate(**payload)).id


def _note(opportunity_id: int | None, **overrides) -> int:
    payload = {
        "kind": Kind.MEETING,
        "title": "Northwind — recruiter screen",
        "transcript": "so this one's fully remote, US only, and the band is 190 to 220 base",
        "source": Source.GRANOLA,
        "external_id": overrides.pop("external_id", "not_test_1"),
    } | overrides
    return notes_svc.create_note(opportunity_id, NoteCreate(**payload)).id


def _result(note_id: int, *fields: tuple[ExtractableField, str, str], **kw) -> ExtractionResult:
    """An `ExtractionResult` as Commit 1 would hand it over — already verified."""
    return ExtractionResult(
        note_id=note_id,
        fields=[ExtractedField(field=f, value=v, evidence=e) for f, v, e in fields],
        model=kw.get("model", "claude-opus-5"),
        prompt_version=kw.get("prompt_version", 1),
    )


_REMOTE = (ExtractableField.WORK_MODE, "remote", "so this one's fully remote")
_SALARY = (ExtractableField.SALARY, "190-220k base", "the band is 190 to 220 base")
_BLURB = (
    ExtractableField.COMPANY_BLURB,
    "Warehouse automation software for mid-size distributors.",
    "we build warehouse automation software",
)


# ═══════════════════════════════════════════════════════════════════════════
# Creating proposals
# ═══════════════════════════════════════════════════════════════════════════


def test_a_verified_field_becomes_a_pending_proposal_with_its_provenance():
    opp = _opportunity()
    note = _note(opp)

    batch = svc.create_from_extraction(_result(note, _REMOTE))

    (proposal,) = batch.created
    assert proposal.field == ExtractableField.WORK_MODE
    assert proposal.proposed_value == "remote"
    assert proposal.status == ProposalStatus.PENDING
    assert proposal.target == ProposalTarget.OPPORTUNITY
    assert proposal.target_id == opp
    # `model` and `prompt_version` are what make a bad revision auditable
    # after the fact, and clearing a bad batch one DELETE.
    assert (proposal.model, proposal.prompt_version) == ("claude-opus-5", 1)
    # the note join, so the panel can say which conversation said this
    assert proposal.note_title == "Northwind — recruiter screen"


def test_nothing_but_this_module_writes_the_columns():
    """Creating a proposal must not touch the target column. The whole feature
    is "propose, never auto-write"; if extraction wrote anything the human gate
    would be decoration."""
    opp = _opportunity()
    svc.create_from_extraction(_result(_note(opp), _REMOTE, _SALARY))

    row = opp_svc.get_opportunity(opp)
    assert row.work_mode is None
    assert row.salary is None


def test_an_unattached_note_has_nowhere_to_write_so_proposes_nothing():
    """7 of 87 notes in the real database are unattached inbox items. A note
    with no opportunity has no target row, so there is nothing to propose
    against — counted, not silently dropped."""
    note = _note(None)

    batch = svc.create_from_extraction(_result(note, _REMOTE))

    assert batch.created == []
    assert [(s.field, s.reason) for s in batch.skipped] == [
        (ExtractableField.WORK_MODE, ProposalSkipReason.NO_TARGET)
    ]


def test_a_company_blurb_with_no_employer_is_skipped_not_guessed():
    """An unknown employer is the ABSENCE of a company row, not a row named
    "TBD" (migration 0005) — so a blurb proposal has no target."""
    opp = _opportunity(company_name=None)
    batch = svc.create_from_extraction(_result(_note(opp), _BLURB, _REMOTE))

    assert [s.reason for s in batch.skipped] == [ProposalSkipReason.NO_TARGET]
    assert [p.field for p in batch.created] == [ExtractableField.WORK_MODE]


# ═══════════════════════════════════════════════════════════════════════════
# Re-extraction rule 2 — never overwrite a human value silently
# ═══════════════════════════════════════════════════════════════════════════


def test_a_populated_column_produces_a_change_proposal_not_a_silent_write():
    opp = _opportunity()
    opp_svc.update_opportunity(opp, OpportunityUpdate(salary="$150k base"))

    batch = svc.create_from_extraction(_result(_note(opp), _SALARY))

    (proposal,) = batch.created
    # The snapshot records what it was proposed AGAINST — audit, not the diff
    # the UI renders (that comes live off the opportunity payload).
    assert proposal.current_value == "$150k base"
    assert proposal.proposed_value == "190-220k base"
    # and the column is untouched until a human says so
    assert opp_svc.get_opportunity(opp).salary == "$150k base"


def test_a_value_the_column_already_holds_is_not_worth_asking_about():
    """MATCHES_CURRENT. This is why an ACCEPTED value needs no memory of its
    own: accepting wrote the column, and the column is the memory."""
    opp = _opportunity()
    opp_svc.update_opportunity(opp, OpportunityUpdate(work_mode="remote"))

    batch = svc.create_from_extraction(_result(_note(opp), _REMOTE))

    assert batch.created == []
    assert [s.reason for s in batch.skipped] == [ProposalSkipReason.MATCHES_CURRENT]


def test_matching_the_current_value_ignores_case_and_whitespace():
    """A value typed by hand as "Austin,  TX" and one read back as "Austin, TX"
    are the same fact. Asking about the difference spends review attention on
    nothing."""
    opp = _opportunity()
    opp_svc.update_opportunity(opp, OpportunityUpdate(location="Austin,  TX"))

    batch = svc.create_from_extraction(
        _result(_note(opp), (ExtractableField.LOCATION, "austin, tx", "we're in Austin"))
    )
    assert [s.reason for s in batch.skipped] == [ProposalSkipReason.MATCHES_CURRENT]


def test_an_empty_string_column_counts_as_empty_not_as_a_value():
    opp = _opportunity()
    opp_svc.update_opportunity(opp, OpportunityUpdate(location="   "))

    batch = svc.create_from_extraction(
        _result(_note(opp), (ExtractableField.LOCATION, "Austin, TX", "we're in Austin"))
    )
    (proposal,) = batch.created
    assert proposal.current_value is None  # a FILL, not a change


# ═══════════════════════════════════════════════════════════════════════════
# Re-extraction rule 1 — a rejection is remembered
# ═══════════════════════════════════════════════════════════════════════════


def test_a_rejected_value_is_never_proposed_again():
    """THE RULE THAT KEEPS THE PANEL WORTH READING. Re-offering a settled
    question every run trains the human to stop looking, which is the failure
    mode that kills a human-in-the-loop feature."""
    opp = _opportunity()
    note = _note(opp)
    (proposal,) = svc.create_from_extraction(_result(note, _REMOTE)).created
    svc.reject(proposal.id)

    # a later prompt version reads the same conversation and says the same thing
    batch = svc.create_from_extraction(_result(note, _REMOTE, prompt_version=2))

    assert batch.created == []
    assert [s.reason for s in batch.skipped] == [ProposalSkipReason.ALREADY_REJECTED]


def test_the_memory_survives_a_capitalisation():
    """Keyed on the raw string, "Remote" after a rejected "remote" sails
    through and the same settled question is asked again — rule 1's failure
    mode arriving through a capitalisation. `value_key` is what closes it."""
    opp = _opportunity()
    note = _note(opp)
    (proposal,) = svc.create_from_extraction(_result(note, _REMOTE)).created
    svc.reject(proposal.id)

    batch = svc.create_from_extraction(
        _result(note, (ExtractableField.WORK_MODE, "  Remote  ", "so this one's fully remote"))
    )
    assert [s.reason for s in batch.skipped] == [ProposalSkipReason.ALREADY_REJECTED]


def test_rejecting_one_value_does_not_silence_a_different_one():
    """The memory is per (note, field, VALUE). Refusing "remote" is not a
    refusal of "hybrid" — that is a different claim and the human may accept
    it."""
    opp = _opportunity()
    note = _note(opp)
    (proposal,) = svc.create_from_extraction(_result(note, _REMOTE)).created
    svc.reject(proposal.id)

    batch = svc.create_from_extraction(
        _result(note, (ExtractableField.WORK_MODE, "hybrid", "two days in the office"))
    )
    assert [p.proposed_value for p in batch.created] == ["hybrid"]


def test_the_rejected_row_is_the_memory_and_there_is_no_second_table():
    """A guard on the mechanism, not just the behaviour: if someone later
    "tidies up" decided rows, rule 1 stops working silently."""
    opp = _opportunity()
    note = _note(opp)
    (proposal,) = svc.create_from_extraction(_result(note, _REMOTE)).created
    svc.reject(proposal.id)

    row = query_one("SELECT * FROM field_proposals WHERE id = %(id)s", {"id": proposal.id})
    assert row["status"] == "rejected"
    assert row["decided_at"] is not None
    assert row["value_key"] == "remote"

    # Clearing a bad batch MUST carry the status predicate. Without it the
    # human's decisions go too, and every rejected value comes straight back.
    with get_conn() as conn:
        conn.execute("DELETE FROM field_proposals WHERE prompt_version = 1 AND status = 'pending'")
    assert svc.get_proposal(proposal.id) is not None


# ═══════════════════════════════════════════════════════════════════════════
# Re-extraction rule 3 — the prompt is what iterates, so version the prompt
# ═══════════════════════════════════════════════════════════════════════════


def test_a_newer_run_replaces_the_pending_row_it_disagrees_with():
    """Nobody decided on the old one, so v2's answer is the one that should be
    on screen. Nothing is lost."""
    opp = _opportunity()
    note = _note(opp)
    svc.create_from_extraction(_result(note, _SALARY))

    batch = svc.create_from_extraction(
        _result(
            note,
            (ExtractableField.SALARY, "$190k-$220k base", "the band is 190 to 220 base"),
            prompt_version=2,
        )
    )

    assert batch.replaced == 1
    (proposal,) = svc.list_for_opportunity(opp)
    assert proposal.proposed_value == "$190k-$220k base"
    assert proposal.prompt_version == 2


def test_one_note_never_shows_two_pending_proposals_for_one_field():
    """Two competing pending rows would make per-field approval incoherent —
    accepting both means one silently overwrites the other. Enforced by a
    partial unique index, not only by the code path above it."""
    opp = _opportunity()
    note = _note(opp)
    svc.create_from_extraction(_result(note, _SALARY))
    svc.create_from_extraction(_result(note, _SALARY, prompt_version=2))

    assert svc.pending_count(opp) == 1

    with pytest.raises(Exception, match="field_proposals_one_pending_idx"):
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO field_proposals (
                    note_id, opportunity_id, target, target_id, field,
                    proposed_value, value_key, evidence, model, prompt_version
                ) VALUES (%s, %s, 'opportunity', %s, 'salary', 'x', 'x', 'x', 'm', 1)
                """,
                (note, opp, opp),
            )


def test_two_notes_may_each_hold_a_pending_proposal_for_the_same_field():
    """Uniqueness is per NOTE, deliberately. Collapsing across the notes of one
    opportunity is SUPERSESSION, which `next_steps.md` §7 parks for Phase C —
    per-note data with per-opportunity uniqueness would half-build it."""
    opp = _opportunity()
    a = _note(opp, external_id="not_a")
    b = _note(opp, external_id="not_b")

    svc.create_from_extraction(_result(a, _SALARY))
    svc.create_from_extraction(
        _result(b, (ExtractableField.SALARY, "$200k", "we landed on 200 for this one"))
    )

    assert svc.pending_count(opp) == 2


# ═══════════════════════════════════════════════════════════════════════════
# The human gate
# ═══════════════════════════════════════════════════════════════════════════


def test_accepting_writes_through_the_service_layer():
    """PRD §2.3 — N writers, one service layer. The LLM is the fourth writer
    and it goes through the same door as the form: a partial-update payload
    into `services.opportunities`, never an UPDATE statement here."""
    opp = _opportunity()
    batch = svc.create_from_extraction(_result(_note(opp), _REMOTE, _SALARY))

    for proposal in batch.created:
        accepted = svc.accept(proposal.id)
        assert accepted.status == ProposalStatus.ACCEPTED
        assert accepted.decided_at is not None

    row = opp_svc.get_opportunity(opp)
    assert row.work_mode == "remote"
    assert row.salary == "190-220k base"


def test_accepting_one_field_leaves_every_other_column_alone():
    """`model_validate({column: value})` is what makes this hold: Pydantic
    records what was passed in, so `exclude_unset` downstream sees exactly one
    key. Get that wrong and accepting a location blanks the salary."""
    opp = _opportunity(job_title="Staff Engineer", salary="$150k base")
    batch = svc.create_from_extraction(
        _result(_note(opp), (ExtractableField.LOCATION, "Austin, TX", "we're in Austin"))
    )

    svc.accept(batch.created[0].id)

    row = opp_svc.get_opportunity(opp)
    assert (row.location, row.job_title, row.salary) == (
        "Austin, TX",
        "Staff Engineer",
        "$150k base",
    )


def test_accepting_a_company_blurb_writes_the_other_table():
    """The one extractable field that is not an `opportunities` column. Its
    target is resolved and STORED when the proposal is made, so a later
    repointing cannot send the blurb to the wrong employer."""
    opp = _opportunity()
    company_id = opp_svc.get_opportunity(opp).company.id
    batch = svc.create_from_extraction(_result(_note(opp), _BLURB))

    (proposal,) = batch.created
    assert proposal.target == ProposalTarget.COMPANY
    assert proposal.target_id == company_id

    svc.accept(proposal.id)
    assert opp_svc.get_company(company_id).blurb.startswith("Warehouse automation")


def test_a_blurb_lands_on_the_company_the_conversation_was_about():
    """Repointing the role at a different employer between proposal and accept
    must not move the blurb with it — the conversation described Northwind."""
    opp = _opportunity()
    northwind = opp_svc.get_opportunity(opp).company.id
    (proposal,) = svc.create_from_extraction(_result(_note(opp), _BLURB)).created

    opp_svc.update_opportunity(opp, OpportunityUpdate(company_name="Globex"))
    globex = opp_svc.get_opportunity(opp).company.id
    assert globex != northwind

    svc.accept(proposal.id)
    assert opp_svc.get_company(northwind).blurb.startswith("Warehouse automation")
    assert opp_svc.get_company(globex).blurb is None


def test_rejecting_writes_nothing_but_the_row():
    opp = _opportunity()
    (proposal,) = svc.create_from_extraction(_result(_note(opp), _REMOTE)).created

    svc.reject(proposal.id)

    assert opp_svc.get_opportunity(opp).work_mode is None
    assert svc.pending_count(opp) == 0


def test_deciding_twice_is_a_conflict_not_a_second_write():
    """Two tabs on one panel is the honest cause, and "already decided" is a
    much better thing to read than a silent second write."""
    opp = _opportunity()
    (proposal,) = svc.create_from_extraction(_result(_note(opp), _REMOTE)).created
    svc.accept(proposal.id)

    with pytest.raises(svc.ProposalNotPending):
        svc.accept(proposal.id)
    with pytest.raises(svc.ProposalNotPending):
        svc.reject(proposal.id)


def test_an_accepted_value_is_not_re_proposed_on_the_next_run():
    """The two rules composing: accepting wrote the column, so the next
    extraction sees MATCHES_CURRENT. No "accepted" memory is needed."""
    opp = _opportunity()
    note = _note(opp)
    (proposal,) = svc.create_from_extraction(_result(note, _REMOTE)).created
    svc.accept(proposal.id)

    batch = svc.create_from_extraction(_result(note, _REMOTE, prompt_version=2))
    assert batch.created == []
    assert [s.reason for s in batch.skipped] == [ProposalSkipReason.MATCHES_CURRENT]


# ═══════════════════════════════════════════════════════════════════════════
# The loop end to end, and the routes
# ═══════════════════════════════════════════════════════════════════════════

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "extraction_note.json").read_text())


def _mock_transport(payload: dict) -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 4321, "output_tokens": 210},
                "content": [{"type": "text", "text": json.dumps(payload)}],
            },
        )

    return httpx2.MockTransport(handler)


def _note_from_fixture(opportunity_id: int) -> int:
    return _note(
        opportunity_id,
        title=FIXTURE["note"]["title"],
        ai_summary=FIXTURE["note"]["ai_summary"],
        transcript=FIXTURE["note"]["transcript"],
        body=FIXTURE["note"]["body"],
    )


def test_a_url_only_in_the_typed_notes_becomes_a_jd_url_proposal():
    """THE POINT OF PHASE E COMMIT 0a. The link lives in what the candidate
    pasted, not in Granola's summary or in speech — so before `body` reached
    extraction this was a NO_EVIDENCE drop, and before `jd_url` was an
    extractable field it could not be proposed at all."""
    url = "https://boards.example/acme/jobs/4417"
    opp = _opportunity()
    note = _note(opp, body=f"Posting: {url}")

    run = svc.extract_note(
        note,
        http_client=httpx2.Client(
            transport=_mock_transport(
                {"fields": [{"field": "jd_url", "value": url, "evidence": url}]}
            )
        ),
    )

    assert run.dropped == []
    (proposal,) = run.created
    assert (proposal.field, proposal.target, proposal.target_id) == (
        ExtractableField.JD_URL,
        ProposalTarget.OPPORTUNITY,
        opp,
    )
    assert proposal.current_value is None

    svc.accept(proposal.id)
    assert opp_svc.get_opportunity(opp).jd_url == url


def test_a_long_jd_text_can_be_rejected():
    """A rejected row's `value_key` lands in `field_proposals_memory_idx`, a
    btree, and a btree entry has a size ceiling (~2.7 KB after compression).
    `jd_text` is the first extractable field whose value is kilobytes, so the
    rejection — not the insert — is where that ceiling would bite. Seeded
    random words rather than a repeated string, because a repeated string
    compresses to nothing and would hide the failure."""
    rng = random.Random(4417)
    vocab = [f"{a}{b}" for a in "bcdfghjklmnpqrstvwz" for b in ("ane", "ost", "ural", "ex", "iv")]
    jd = "\n".join(" ".join(rng.choice(vocab) for _ in range(14)) for _ in range(160))
    assert len(jd) > 10_000

    opp = _opportunity()
    note = _note(opp, body=jd)
    batch = svc.create_from_extraction(_result(note, (ExtractableField.JD_TEXT, jd, jd)))
    (proposal,) = batch.created

    assert svc.reject(proposal.id).status == ProposalStatus.REJECTED

    # and the rejection is still the memory — the hash index changed how the
    # lookup is served, not what it answers
    again = svc.create_from_extraction(_result(note, (ExtractableField.JD_TEXT, jd, jd)))
    assert [s.reason for s in again.skipped] == [ProposalSkipReason.ALREADY_REJECTED]


def test_extract_note_runs_the_whole_loop_and_stamps_the_processing_state():
    opp = _opportunity()
    note = _note_from_fixture(opp)

    run = svc.extract_note(
        note, http_client=httpx2.Client(transport=_mock_transport(FIXTURE["response_ok"]))
    )

    assert {p.field for p in run.created} == set(ExtractableField)
    assert run.dropped == []
    assert (run.input_tokens, run.output_tokens) == (4321, 210)

    # "what still needs processing?" is now a query, not a guess
    extracted_at, version = svc.last_extracted(note)
    assert extracted_at is not None
    assert version == get_settings().extraction_prompt_version


def test_the_two_funnels_are_reported_separately():
    """A DROP is the evidence check refusing a value the model could not quote;
    a SKIP is this module declining to ask a settled question. Reading them as
    one number hides which half of the pipeline is doing the work."""
    opp = _opportunity()
    note = _note_from_fixture(opp)
    # pre-fill one column so the same run produces a skip as well as a drop
    opp_svc.update_opportunity(opp, OpportunityUpdate(job_title="Staff Backend Engineer"))

    run = svc.extract_note(
        note,
        http_client=httpx2.Client(transport=_mock_transport(FIXTURE["response_hallucinated"])),
    )

    assert [d.field for d in run.dropped] == [ExtractableField.SALARY]
    assert [s.reason for s in run.skipped] == [ProposalSkipReason.MATCHES_CURRENT]
    assert run.created == []


def test_the_routes_carry_the_whole_gate():
    opp = _opportunity()
    note = _note(opp)
    (proposal,) = svc.create_from_extraction(_result(note, _REMOTE, _SALARY)).created[:1]

    listed = client.get(f"/api/opportunities/{opp}/proposals")
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    accepted = client.post(f"/api/proposals/{proposal.id}/accept")
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert client.post(f"/api/proposals/{proposal.id}/accept").status_code == 409

    remaining = client.get(f"/api/opportunities/{opp}/proposals").json()
    assert len(remaining) == 1
    rejected = client.post(f"/api/proposals/{remaining[0]['id']}/reject")
    assert rejected.status_code == 200

    # decided rows are still readable — that is how you audit what the gate refused
    everything = client.get(f"/api/opportunities/{opp}/proposals?include_decided=true").json()
    assert sorted(p["status"] for p in everything) == ["accepted", "rejected"]


def test_extracting_without_a_key_is_a_503_not_a_500(monkeypatch: pytest.MonkeyPatch):
    """The app is fine; this one capability is not configured. The frontend
    gates the button on `health.anthropic_configured` for the same reason."""
    opp = _opportunity()
    note = _note(opp)
    from app import anthropic_client
    from app.config import Settings

    fake = Settings(database_url=TEST_DATABASE_URL, anthropic_api_key="")
    monkeypatch.setattr(anthropic_client, "get_settings", lambda: fake)

    assert client.post(f"/api/notes/{note}/extract").status_code == 503


def test_unknown_ids_are_404s():
    assert client.post("/api/proposals/999/accept").status_code == 404
    assert client.post("/api/proposals/999/reject").status_code == 404
    assert client.post("/api/notes/999/extract").status_code == 404
    assert client.get("/api/opportunities/999/proposals").json() == []


# ── Commit 3 — the resumability query ────────────────────────────────────────
#
# `needing_extraction` is what makes the bulk pass resumable instead of
# all-or-nothing, so it gets tests of its own rather than being trusted because
# it looks obvious. Every claim here is one the overnight run depends on.


def test_needing_extraction_returns_only_outstanding_work():
    opp = _opportunity()
    done = _note(opp, external_id="not_done")
    todo = _note(opp, external_id="not_todo")
    notes_svc.mark_extracted(done, 1)

    outstanding = [n["id"] for n in notes_svc.needing_extraction(1)]

    assert todo in outstanding
    assert done not in outstanding


def test_a_prompt_bump_makes_finished_notes_outstanding_again():
    """Re-extract when the PROMPT changes, not when the note changes. Notes are
    effectively immutable once synced; the prompt is what iterates, and a gate
    that only watched the note could never see our own pipeline change."""
    opp = _opportunity()
    note = _note(opp, external_id="not_bump")
    notes_svc.mark_extracted(note, 1)

    assert note not in [n["id"] for n in notes_svc.needing_extraction(1)]
    assert note in [n["id"] for n in notes_svc.needing_extraction(2)]


def test_rolling_the_prompt_version_back_does_not_rerun_everything():
    """`IS NULL OR <`, deliberately not `<>`. v3 turned out bad and you returned
    to v2 — that must not cost another full-corpus pass."""
    opp = _opportunity()
    note = _note(opp, external_id="not_rollback")
    notes_svc.mark_extracted(note, 3)

    assert note not in [n["id"] for n in notes_svc.needing_extraction(2)]


def test_a_half_completed_batch_leaves_exactly_the_unprocessed_notes_outstanding():
    """THE RESUMABILITY CLAIM. `record_extraction` stamps the note LAST, after
    its proposals commit, so the query is always exactly the remaining work —
    with no progress file that could disagree with the database."""
    opp = _opportunity()
    processed = _note(opp, external_id="not_half_a")
    unprocessed = _note(opp, external_id="not_half_b")

    svc.record_extraction(_result(processed, _REMOTE))

    outstanding = [n["id"] for n in notes_svc.needing_extraction(1)]
    assert unprocessed in outstanding
    assert processed not in outstanding


def test_selection_can_be_narrowed_to_one_opportunity_and_still_respects_the_gate():
    """A rehearsal run must never re-process what it already did."""
    mine = _opportunity()
    other = _opportunity()
    first = _note(mine, external_id="not_arc_a")
    second = _note(mine, external_id="not_arc_b")
    _note(other, external_id="not_arc_c")

    assert {n["id"] for n in notes_svc.needing_extraction(1, opportunity_ids=[mine])} == {
        first,
        second,
    }

    notes_svc.mark_extracted(first, 1)
    assert {n["id"] for n in notes_svc.needing_extraction(1, opportunity_ids=[mine])} == {second}


def test_notes_come_back_in_review_order_chronological_within_an_opportunity():
    """Sorted for READING, not for running — batch results arrive unordered
    anyway. Yield tracks a note's stage, so the arc has to read as a progression
    or a quiet late note looks like a broken prompt."""
    from datetime import UTC, datetime

    opp = _opportunity()
    late = _note(opp, external_id="not_late", occurred_at=datetime(2026, 3, 2, tzinfo=UTC))
    early = _note(opp, external_id="not_early", occurred_at=datetime(2026, 1, 2, tzinfo=UTC))
    middle = _note(opp, external_id="not_mid", occurred_at=datetime(2026, 2, 2, tzinfo=UTC))
    loose = _note(None, external_id="not_loose", occurred_at=datetime(2026, 1, 1, tzinfo=UTC))

    ordered = [n["id"] for n in notes_svc.needing_extraction(1)]
    assert [i for i in ordered if i in {early, middle, late}] == [early, middle, late]
    # unattached notes sort last — they can only ever produce NO_TARGET skips
    assert ordered.index(loose) > ordered.index(late)


# ── Commit 3 follow-up — collapsing IDENTICAL competing proposals ────────────
#
# Measured on the first full-corpus pass: 24 of 206 proposals were byte-identical
# repeats of a question already pending from another note. Not supersession —
# see `ProposalSkipReason.ALREADY_PROPOSED`.


def test_the_same_value_from_a_second_note_is_not_asked_twice():
    opp = _opportunity()
    first = _note(opp, external_id="not_dup_a")
    second = _note(opp, external_id="not_dup_b")

    svc.create_from_extraction(_result(first, _REMOTE))
    run = svc.create_from_extraction(_result(second, _REMOTE))

    assert run.created == []
    assert [s.reason for s in run.skipped] == [ProposalSkipReason.ALREADY_PROPOSED]
    assert svc.pending_count(opp) == 1


def test_a_DIFFERENT_value_from_a_second_note_is_still_asked():
    """The line this must not cross. Collapsing identical values is safe;
    picking a winner among different ones is supersession, which the system
    cannot judge and `next_steps.md` §7 parks."""
    opp = _opportunity()
    first = _note(opp, external_id="not_diff_a")
    second = _note(opp, external_id="not_diff_b")

    svc.create_from_extraction(
        _result(first, (ExtractableField.JOB_TITLE, "Senior Engineer", "Senior Engineer"))
    )
    run = svc.create_from_extraction(
        _result(second, (ExtractableField.JOB_TITLE, "Staff Engineer", "Staff Engineer"))
    )

    assert [p.proposed_value for p in run.created] == ["Staff Engineer"]
    assert svc.pending_count(opp) == 2


def test_the_duplicate_check_normalises_like_every_other_comparison():
    """`value_key`, not the raw string — otherwise "Remote" from a second note
    sails past a pending "remote", which is the same capitalisation hole
    `value_key` was introduced to close for rejections."""
    opp = _opportunity()
    first = _note(opp, external_id="not_case_a")
    second = _note(opp, external_id="not_case_b")

    svc.create_from_extraction(_result(first, _REMOTE))
    run = svc.create_from_extraction(
        _result(second, (ExtractableField.WORK_MODE, "REMOTE", "fully REMOTE role"))
    )

    assert [s.reason for s in run.skipped] == [ProposalSkipReason.ALREADY_PROPOSED]
    assert svc.pending_count(opp) == 1


def test_re_extracting_one_note_does_not_suppress_its_own_field():
    """The `note_id <> :note_id` predicate. Without it a note would find the
    pending row the insert path is about to replace, and skip its own field
    forever — so a prompt bump would silently stop updating anything."""
    opp = _opportunity()
    note = _note(opp, external_id="not_self")

    svc.create_from_extraction(_result(note, _REMOTE))
    run = svc.create_from_extraction(_result(note, _REMOTE, prompt_version=2))

    assert run.skipped == []
    assert run.replaced == 1
    assert [p.proposed_value for p in run.created] == ["remote"]
    assert svc.pending_count(opp) == 1


def test_an_identical_value_on_a_DIFFERENT_opportunity_is_untouched():
    """Scoped to the opportunity: two roles can both be remote, and each is
    its own question."""
    mine = _opportunity()
    other = _opportunity()
    svc.create_from_extraction(_result(_note(mine, external_id="not_scope_a"), _REMOTE))
    run = svc.create_from_extraction(_result(_note(other, external_id="not_scope_b"), _REMOTE))

    assert len(run.created) == 1
    assert svc.pending_count(other) == 1

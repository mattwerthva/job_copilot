"""Tests for `services.opportunities.merge_opportunity` and its endpoint —
`requirements/018_opportunity_merge.md` §3, step M1.

Child rows are inserted with raw SQL rather than through their services: what
is under test is where each row ends up, and a fixture that runs extraction or
the agent to get one proposal would test those instead.

The cast is the doc's case: one Globex role created twice, once from mail and
once from a Granola folder, sharing the company row and the POC.
"""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import db_migrate
from app.db import get_conn, query, query_one
from app.enums import OpportunityKind, ProposalStatus, Status
from app.main import app
from app.models import ContactCreate, OpportunityCreate, OpportunityUpdate
from app.services import opportunities as svc
from app.services import proposals

client = TestClient(app)

#: Every table with an FK to opportunities (checked against pg_constraint).
CHILD_TABLES = (
    "notes",
    "emails",
    "chunks",
    "status_changes",
    "opportunity_contacts",
    "field_proposals",
    "agent_suggestions",
    "briefs",
)


@pytest.fixture(scope="session", autouse=True)
def _schema() -> None:
    db_migrate.reset()


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    with get_conn() as conn:
        conn.execute(
            f"TRUNCATE {', '.join(CHILD_TABLES)}, contacts, opportunities, companies, "
            "agent_runs RESTART IDENTITY CASCADE"
        )
    yield


# ── builders ─────────────────────────────────────────────────────────────────


def _opp(**fields) -> int:
    return svc.create_opportunity(OpportunityCreate(company_name="Globex", **fields)).id


def _set(opp_id: int, **columns) -> None:
    sets = ", ".join(f"{c} = %({c})s" for c in columns)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE opportunities SET {sets} WHERE id = %(id)s", {**columns, "id": opp_id}
        )


def _note(opp_id: int, title: str = "Call") -> int:
    with get_conn() as conn:
        note = conn.execute(
            "INSERT INTO notes (opportunity_id, title, body) VALUES (%s, %s, 'body') RETURNING id",
            (opp_id, title),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO chunks (note_id, opportunity_id, ordinal, content) "
            "VALUES (%s, %s, 0, 'x')",
            (note, opp_id),
        )
    return note


def _email(opp_id: int) -> int:
    with get_conn() as conn:
        return conn.execute(
            "INSERT INTO emails (opportunity_id, triage_status, subject) "
            "VALUES (%s, 'matched', 'Re: role') RETURNING id",
            (opp_id,),
        ).fetchone()["id"]


def _proposal(
    opp_id: int, note_id: int, field: str, value: str, *, current=None, status="pending"
) -> int:
    with get_conn() as conn:
        return conn.execute(
            """
            INSERT INTO field_proposals (note_id, opportunity_id, target, target_id, field,
                current_value, proposed_value, value_key, evidence, model, prompt_version,
                status)
            VALUES (%s, %s, 'opportunity', %s, %s, %s, %s, lower(%s), 'said so', 'm', 1, %s)
            RETURNING id
            """,
            (note_id, opp_id, opp_id, field, current, value, value, status),
        ).fetchone()["id"]


def _suggestion(opp_id: int, dedup_key: str = "follow_up") -> int:
    with get_conn() as conn:
        return conn.execute(
            "INSERT INTO agent_suggestions (opportunity_id, kind, dedup_key, title, rationale) "
            "VALUES (%s, 'follow_up', %s, 'Follow up', 'quiet') RETURNING id",
            (opp_id, dedup_key),
        ).fetchone()["id"]


def _brief(opp_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO briefs (opportunity_id, note_fingerprints, email_ids, "
            "dropped_transcripts, estimated_tokens) VALUES (%s, %s, '{}', '{}', 0)",
            (opp_id, json.dumps({})),
        )


def _contact(opp_id: int, name: str) -> int:
    contact = svc.create_contact(opp_id, ContactCreate(name=name))
    assert contact
    return contact.id


def _link(opp_id: int, contact_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO opportunity_contacts (opportunity_id, contact_id) VALUES (%s, %s)",
            (opp_id, contact_id),
        )


def _counts_by_opportunity() -> dict[str, dict[int, int]]:
    """{table: {opportunity_id: rows}} — the whole child-table picture."""
    return {
        t: {
            r["opportunity_id"]: r["n"]
            for r in query(f"SELECT opportunity_id, count(*) AS n FROM {t} GROUP BY 1")
        }
        for t in CHILD_TABLES
    }


def _totals() -> dict[str, int]:
    return {t: query_one(f"SELECT count(*) AS n FROM {t}")["n"] for t in CHILD_TABLES}


def _the_doc_case() -> tuple[int, int]:
    """Keeper born from mail; the duplicate from a Granola folder, a day later."""
    keeper = _opp(job_title="Staff AI Engineer", status=Status.SCREENING)
    _email(keeper)
    _email(keeper)

    dup = _opp(job_title="Staff SE, AI")
    _set(dup, external_folder_id="fol_globex")
    n1, n2 = _note(dup, "Intro"), _note(dup, "Tech screen")
    _email(dup)
    _proposal(dup, n1, "job_title", "Staff SE, AI", current="Staff SE, AI")
    _proposal(dup, n2, "location", "Remote")
    _suggestion(dup)
    _brief(dup)
    _contact(dup, "Dana Whitfield")
    return keeper, dup


# ── the merge ────────────────────────────────────────────────────────────────


def test_every_child_table_moves_and_the_cascade_takes_nothing():
    keeper, dup = _the_doc_case()
    before = _totals()

    result = svc.merge_opportunity(keeper, dup)

    assert result.moved.model_dump() == {
        "notes": 2,
        "emails": 1,
        "chunks": 2,
        "contacts": 1,
        # its creation row: the keeper's timeline then shows both births,
        # which is the trace the doc's §7 relies on instead of a synthetic note
        "status_changes": 1,
        "field_proposals": 2,
        "agent_suggestions": 1,
        "briefs": 1,
    }
    assert svc.get_opportunity(dup) is None
    # Nothing was cascaded away: the only rows that vanished are the
    # duplicate's contact links, which were copied to the keeper first.
    after = _totals()
    assert after == before
    # ...and every child row now belongs to the keeper.
    assert all(set(by_opp) == {keeper} for by_opp in _counts_by_opportunity().values())


def test_status_history_moves_with_the_duplicate():
    keeper = _opp()
    dup = _opp()
    svc.update_opportunity(dup, OpportunityUpdate(status=Status.APPLIED))

    result = svc.merge_opportunity(keeper, dup)

    assert result.moved.status_changes == 2  # its creation + the move to applied
    rows = query("SELECT opportunity_id, to_status FROM status_changes ORDER BY id")
    assert {r["opportunity_id"] for r in rows} == {keeper}
    assert [r["to_status"] for r in rows][-1] == Status.APPLIED
    # History moved; current status did not — it is a column, not derived.
    assert result.keeper.status == Status.BOOKMARK


def test_a_moved_opportunity_proposal_writes_to_the_keeper_when_accepted():
    """`accept` writes by `target_id`. Left on the duplicate, it would raise."""
    keeper, dup = _the_doc_case()
    (location,) = [p for p in proposals.list_for_opportunity(dup) if p.field == "location"]

    svc.merge_opportunity(keeper, dup)
    proposals.accept(location.id)

    opp = svc.get_opportunity(keeper)
    assert opp and opp.location == "Remote"


def test_contacts_are_a_union_and_the_shared_one_is_not_counted():
    keeper, dup = _opp(), _opp()
    shared = _contact(keeper, "Dana Whitfield")
    _link(dup, shared)
    _contact(keeper, "Sam Ortiz")
    only_dup = _contact(dup, "Riley Chen")

    result = svc.merge_opportunity(keeper, dup)

    assert result.moved.contacts == 1
    linked = {c.id for c in svc.list_contacts(keeper)}
    assert len(linked) == 3 and {shared, only_dup} <= linked


def test_the_keeper_wins_and_its_empty_fields_are_filled():
    keeper = _opp(job_title="Staff AI Engineer", salary="   ", notes="Recruiter: strong fit.")
    dup = _opp(job_title="Staff SE, AI", salary="$200k", location="Remote", excitement=4)
    _set(dup, external_folder_id="fol_globex", notes="Folder created after the screen.")
    poc = _contact(dup, "Dana Whitfield")
    _set(dup, primary_contact_id=poc)

    result = svc.merge_opportunity(keeper, dup)

    k = result.keeper
    assert k.job_title == "Staff AI Engineer"  # set on the keeper: kept
    assert k.salary == "$200k"  # blank counts as empty
    assert (k.location, k.excitement, k.primary_contact_id) == ("Remote", 4, poc)
    assert k.notes == (
        f"Recruiter: strong fit.\n\nMerged from #{dup}:\nFolder created after the screen."
    )
    # Not on OpportunityOut; it is the inbox's folder mapping.
    assert query_one("SELECT external_folder_id FROM opportunities WHERE id = %s", (keeper,)) == {
        "external_folder_id": "fol_globex"
    }
    assert set(result.filled_fields) == {
        "salary",
        "location",
        "excitement",
        "primary_contact_id",
        "external_folder_id",
        "notes",
    }


def test_a_folder_already_on_the_keeper_is_kept():
    keeper, dup = _opp(), _opp()
    _set(keeper, external_folder_id="fol_keeper")
    _set(dup, external_folder_id="fol_dup")

    result = svc.merge_opportunity(keeper, dup)

    assert "external_folder_id" not in result.filled_fields
    row = query_one("SELECT external_folder_id FROM opportunities WHERE id = %s", (keeper,))
    assert row == {"external_folder_id": "fol_keeper"}


def test_pending_proposals_are_repriced_against_the_keeper():
    keeper = _opp(location="NYC")
    dup = _opp()
    note = _note(dup)
    pending = _proposal(dup, note, "location", "Remote")  # priced against dup's empty field
    decided = _proposal(dup, note, "salary", "$1", status=ProposalStatus.REJECTED.value)
    # The keeper's own pending proposal, priced before the merge filled `salary`.
    _set(dup, salary="$200k")
    own = _proposal(keeper, _note(keeper), "salary", "$180k")

    svc.merge_opportunity(keeper, dup)

    def current(pid: int):
        return query_one("SELECT current_value FROM field_proposals WHERE id = %s", (pid,))[
            "current_value"
        ]

    assert current(pending) == "NYC"
    assert current(own) == "$200k"
    assert current(decided) is None  # history is left as it was decided


def test_a_repeated_pending_suggestion_is_dismissed_not_a_unique_violation():
    keeper, dup = _opp(), _opp()
    kept = _suggestion(keeper, "follow_up")
    repeat = _suggestion(dup, "follow_up")
    other = _suggestion(dup, "status_change:interviewing")

    result = svc.merge_opportunity(keeper, dup)

    assert result.suggestions_dismissed == 1
    assert result.moved.agent_suggestions == 2
    status = {
        r["id"]: r["status"]
        for r in query(
            "SELECT id, status FROM agent_suggestions WHERE opportunity_id = %s", (keeper,)
        )
    }
    assert status == {kept: "pending", repeat: "dismissed", other: "pending"}


# ── refusals ─────────────────────────────────────────────────────────────────


def test_refusals():
    keeper = _opp()
    reference = _opp(kind=OpportunityKind.REFERENCE)

    with pytest.raises(svc.MergeRefused):
        svc.merge_opportunity(keeper, keeper)
    with pytest.raises(svc.MergeRefused):
        svc.merge_opportunity(keeper, reference)
    with pytest.raises(svc.MergeTargetMissing):
        svc.merge_opportunity(keeper, 9999)
    with pytest.raises(svc.MergeTargetMissing):
        svc.merge_opportunity(9999, keeper)
    assert svc.get_opportunity(reference) is not None


def test_the_endpoint_maps_refusals_to_status_codes():
    keeper = _opp()
    reference = _opp(kind=OpportunityKind.REFERENCE)

    def merge(k: int, d: int) -> int:
        return client.post(f"/api/opportunities/{k}/merge", json={"duplicate_id": d}).status_code

    assert merge(keeper, keeper) == 409
    assert merge(keeper, reference) == 409
    assert merge(keeper, 9999) == 404


# ── dry run ──────────────────────────────────────────────────────────────────


def test_a_dry_run_writes_nothing_and_previews_the_real_counts():
    keeper, dup = _the_doc_case()
    snapshot = _counts_by_opportunity()
    url = f"/api/opportunities/{keeper}/merge"

    preview = client.post(url, json={"duplicate_id": dup, "dry_run": True})

    assert preview.status_code == 200
    body = preview.json()
    assert body["dry_run"] is True
    assert body["duplicate"]["job_title"] == "Staff SE, AI"
    assert body["keeper"]["job_title"] == "Staff AI Engineer"
    assert _counts_by_opportunity() == snapshot
    assert svc.get_opportunity(dup) is not None
    opp = svc.get_opportunity(keeper)
    assert opp and opp.notes is None  # the fill rolled back too

    real = client.post(url, json={"duplicate_id": dup}).json()
    assert real["dry_run"] is False
    assert real["moved"] == body["moved"]
    assert real["filled_fields"] == body["filled_fields"]
    assert svc.get_opportunity(dup) is None

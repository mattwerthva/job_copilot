"""Tests for `app.services.timeline` (WP1.2).

Runs against a DEDICATED test database (`job_copilot_test`), never the
`job_copilot` dev database — see the module-level fixtures below.

Cross-WP note: `build_timeline` calls `services.opportunities.list_status_changes`
and `get_opportunity_detail` also calls `get_opportunity` / `list_contacts` /
`get_contact` — all WP1.1 stubs that may still raise `NotImplementedError`
while WP1.1 is in flight. These tests monkeypatch those specific functions
with minimal, contract-shaped fakes (same signature/return type, backed by
direct SQL) so this suite doesn't depend on WP1.1 landing first. Once WP1.1
merges, the real functions are exercised end-to-end at integration time —
nothing in `timeline.py` itself needs to change.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest

from app import db, enums, models
from app.services import notes, timeline
from app.services import opportunities as opportunities_service
from tests.conftest import TEST_DATABASE_URL  # single source of truth


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()  # build the test DB via Alembic migrations (0001 → head)


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, "
            "status_changes, sync_state RESTART IDENTITY CASCADE"
        )
    yield


def _insert_opportunity(company: str = "Acme Corp") -> int:
    co = db.execute(
        "INSERT INTO companies (name) VALUES (%s) "
        "ON CONFLICT (lower(name)) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (company,),
    )
    row = db.execute("INSERT INTO opportunities (company_id) VALUES (%s) RETURNING id", (co["id"],))
    assert row is not None
    return row["id"]


def _insert_email(opportunity_id: int, subject: str, occurred_at: datetime) -> int:
    row = db.execute(
        "INSERT INTO emails (opportunity_id, subject, occurred_at) VALUES (%s, %s, %s) "
        "RETURNING id",
        (opportunity_id, subject, occurred_at),
    )
    assert row is not None
    return row["id"]


def _insert_status_change(
    opportunity_id: int, from_status: str | None, to_status: str, changed_at: datetime
) -> int:
    row = db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (opportunity_id, from_status, to_status, changed_at),
    )
    assert row is not None
    return row["id"]


def _fake_get_opportunity(opportunity_id: int) -> models.OpportunityOut | None:
    # Resolves the employer, because the real service does (migration 0005) and a
    # stand-in that returns a different shape tests nothing useful.
    row = db.query_one(
        """
        SELECT o.*, co.id AS co_id, co.name AS co_name, co.url AS co_url, co.blurb AS co_blurb
        FROM opportunities o
        LEFT JOIN companies co ON co.id = o.company_id
        WHERE o.id = %s
        """,
        (opportunity_id,),
    )
    if row is None:
        return None
    company = None
    if row.pop("co_id") is not None:
        company = models.CompanyOut(
            id=row["company_id"],
            name=row.pop("co_name"),
            url=row.pop("co_url"),
            blurb=row.pop("co_blurb"),
        )
    for stale in ("co_name", "co_url", "co_blurb"):
        row.pop(stale, None)
    return models.OpportunityOut(**row, company=company)


def _fake_list_contacts(opportunity_id: int) -> list[models.LinkedContactOut]:
    rows = db.query(
        """
        SELECT c.*,
               (SELECT count(*) FROM opportunity_contacts x WHERE x.contact_id = c.id)
                 AS opportunity_count
        FROM contacts c
        JOIN opportunity_contacts oc ON oc.contact_id = c.id
        WHERE oc.opportunity_id = %s ORDER BY c.id
        """,
        (opportunity_id,),
    )
    return [models.LinkedContactOut(**row) for row in rows]


def _fake_get_contact(contact_id: int) -> models.ContactOut | None:
    row = db.query_one("SELECT * FROM contacts WHERE id = %s", (contact_id,))
    return models.ContactOut(**row) if row else None


def _fake_list_status_changes(opportunity_id: int) -> list[models.StatusChangeOut]:
    rows = db.query(
        "SELECT * FROM status_changes WHERE opportunity_id = %s ORDER BY changed_at DESC, id DESC",
        (opportunity_id,),
    )
    return [models.StatusChangeOut(**row) for row in rows]


@pytest.fixture(autouse=True)
def _fake_opportunities_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for WP1.1's not-yet-implemented opportunities service."""
    monkeypatch.setattr(opportunities_service, "get_opportunity", _fake_get_opportunity)
    monkeypatch.setattr(opportunities_service, "list_contacts", _fake_list_contacts)
    monkeypatch.setattr(opportunities_service, "get_contact", _fake_get_contact)
    monkeypatch.setattr(opportunities_service, "list_status_changes", _fake_list_status_changes)


# ── build_timeline: ordering contract ────────────────────────────────────────


def test_build_timeline_merges_and_orders_newest_first_with_tiebreaks() -> None:
    opp_id = _insert_opportunity()

    t1 = datetime(2026, 7, 1, tzinfo=UTC)  # oldest
    t3 = datetime(2026, 8, 2, tzinfo=UTC)  # tied timestamp for email x2 + note
    t4 = datetime(2026, 8, 3, tzinfo=UTC)  # newest

    _insert_status_change(opp_id, None, "bookmark", t1)

    email1_id = _insert_email(opp_id, "Email A", t3)
    email2_id = _insert_email(opp_id, "Email B", t3)  # later id, same timestamp

    note1 = notes.create_note(opp_id, models.NoteCreate(kind=enums.Kind.NOTE, occurred_at=t3))

    meeting1 = notes.create_note(opp_id, models.NoteCreate(kind=enums.Kind.MEETING, occurred_at=t4))

    result = timeline.build_timeline(opp_id)

    assert [event.id for event in result] == [
        f"meeting:{meeting1.id}",
        f"email:{email2_id}",
        f"email:{email1_id}",
        f"note:{note1.id}",
        "status_change:1",
    ]
    # Newest first overall.
    occurred_ats = [event.occurred_at for event in result]
    assert occurred_ats == sorted(occurred_ats, reverse=True)


def test_build_timeline_uses_coalesce_created_at_when_occurred_at_null() -> None:
    opp_id = _insert_opportunity()
    fallback_time = datetime(2020, 1, 1, tzinfo=UTC)
    row = db.execute(
        "INSERT INTO notes (opportunity_id, kind, source, created_at) "
        "VALUES (%s, 'note', 'manual', %s) RETURNING id",
        (opp_id, fallback_time),
    )
    assert row is not None
    note_id = row["id"]

    result = timeline.build_timeline(opp_id)
    assert len(result) == 1
    assert result[0].id == f"note:{note_id}"
    assert result[0].occurred_at == fallback_time


def test_build_timeline_excludes_dismissed_notes() -> None:
    opp_id = _insert_opportunity()
    note = notes.create_note(opp_id, models.NoteCreate(title="dismiss me"))
    notes.dismiss_note(note.id)

    assert timeline.build_timeline(opp_id) == []


def test_build_timeline_excludes_unassigned_notes() -> None:
    opp_id = _insert_opportunity()
    notes.create_note(None, models.NoteCreate(title="unassigned"))  # not opp_id

    assert timeline.build_timeline(opp_id) == []


def test_build_timeline_empty_for_opportunity_with_no_activity() -> None:
    opp_id = _insert_opportunity()
    assert timeline.build_timeline(opp_id) == []


# ── get_opportunity_detail ───────────────────────────────────────────────────


def test_get_opportunity_detail_unknown_returns_none() -> None:
    assert timeline.get_opportunity_detail(999_999) is None


def test_get_opportunity_detail_composes_contacts_and_timeline() -> None:
    opp_id = _insert_opportunity("Helix")
    contact_row = db.execute("INSERT INTO contacts (name) VALUES (%s) RETURNING id", ("Jordan",))
    assert contact_row is not None
    contact_id = contact_row["id"]
    db.execute(
        "INSERT INTO opportunity_contacts (opportunity_id, contact_id) VALUES (%s, %s)",
        (opp_id, contact_id),
    )
    db.execute(
        "UPDATE opportunities SET primary_contact_id = %s WHERE id = %s", (contact_id, opp_id)
    )
    notes.create_note(opp_id, models.NoteCreate(title="kickoff note"))

    detail = timeline.get_opportunity_detail(opp_id)

    assert detail is not None
    assert detail.id == opp_id
    assert detail.company is not None and detail.company.name == "Helix"
    assert [c.id for c in detail.contacts] == [contact_id]
    assert detail.primary_contact is not None
    assert detail.primary_contact.id == contact_id
    assert len(detail.timeline) == 1

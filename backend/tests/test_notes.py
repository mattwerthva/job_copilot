"""Tests for `app.services.notes` (WP1.2).

Runs against a DEDICATED test database (`job_copilot_test`), never the
`job_copilot` dev database — see the module-level fixtures below, which patch
`app.db.get_settings` for the duration of each test.

Cross-WP note: `attach_note` calls `services.opportunities.create_opportunity`
/ `get_opportunity`, which are WP1.1's stubs and may still raise
`NotImplementedError` while WP1.1 is in flight. Those two tests monkeypatch
the opportunities-service functions with a minimal, contract-shaped fake
(same signature/return type) so this suite doesn't depend on WP1.1 landing
first; once WP1.1 merges, the real functions are exercised end-to-end at
integration time.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest

from app import db, enums, models
from app.services import notes
from tests.conftest import TEST_DATABASE_URL  # single source of truth


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()  # build the test DB via Alembic migrations (0001 → head)


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point `app.db`'s connections at the WP1.2 test database only."""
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


# ── create_note ─────────────────────────────────────────────────────────────


def test_create_note_manual_defaults() -> None:
    opp_id = _insert_opportunity()
    note = notes.create_note(opp_id, models.NoteCreate(title="Called recruiter", body="left VM"))

    assert note.id is not None
    assert note.opportunity_id == opp_id
    assert note.kind is enums.Kind.NOTE
    assert note.source is enums.Source.MANUAL
    assert note.title == "Called recruiter"


def test_create_note_unassigned_lands_in_inbox() -> None:
    note = notes.create_note(None, models.NoteCreate(title="Inbound ping"))
    assert note.opportunity_id is None


def test_create_note_rejects_meeting_fields_on_kind_note() -> None:
    with pytest.raises(ValueError):
        notes.create_note(
            None,
            models.NoteCreate(kind=enums.Kind.NOTE, transcript="hello"),
        )


def test_create_meeting_with_attendees_and_transcript() -> None:
    opp_id = _insert_opportunity()
    note = notes.create_note(
        opp_id,
        models.NoteCreate(
            kind=enums.Kind.MEETING,
            title="Screen",
            meeting_type=enums.MeetingType.ZOOM,
            attendees=[models.Attendee(name="Jordan", email="jordan@example.com")],
            transcript="...",
            occurred_at=datetime(2026, 8, 1, tzinfo=UTC),
        ),
    )
    assert note.kind is enums.Kind.MEETING
    assert note.meeting_type is enums.MeetingType.ZOOM
    assert note.attendees == [models.Attendee(name="Jordan", email="jordan@example.com")]
    assert note.transcript == "..."


# ── get_note / list_notes ────────────────────────────────────────────────────


def test_get_note_unknown_returns_none() -> None:
    assert notes.get_note(999_999) is None


def test_list_notes_orders_effective_date_desc_then_id_desc() -> None:
    opp_id = _insert_opportunity()
    older = notes.create_note(
        opp_id, models.NoteCreate(title="older", occurred_at=datetime(2026, 1, 1, tzinfo=UTC))
    )
    newer = notes.create_note(
        opp_id, models.NoteCreate(title="newer", occurred_at=datetime(2026, 6, 1, tzinfo=UTC))
    )
    # Same effective date as `newer` but inserted later -> higher id, must win the tie.
    tie_newer_id = notes.create_note(
        opp_id, models.NoteCreate(title="tie", occurred_at=datetime(2026, 6, 1, tzinfo=UTC))
    )

    result = notes.list_notes(opp_id)
    assert [n.id for n in result] == [tie_newer_id.id, newer.id, older.id]


def test_list_notes_excludes_dismissed_by_default() -> None:
    opp_id = _insert_opportunity()
    note = notes.create_note(opp_id, models.NoteCreate(title="will be dismissed"))
    notes.dismiss_note(note.id)

    assert notes.list_notes(opp_id) == []
    assert [n.id for n in notes.list_notes(opp_id, include_dismissed=True)] == [note.id]


def test_list_notes_filters_by_kind() -> None:
    opp_id = _insert_opportunity()
    notes.create_note(opp_id, models.NoteCreate(kind=enums.Kind.NOTE, title="a note"))
    notes.create_note(opp_id, models.NoteCreate(kind=enums.Kind.MEETING, title="a meeting"))

    only_notes = notes.list_notes(opp_id, kind=enums.Kind.NOTE)
    only_meetings = notes.list_notes(opp_id, kind=enums.Kind.MEETING)
    assert [n.kind for n in only_notes] == [enums.Kind.NOTE]
    assert [n.kind for n in only_meetings] == [enums.Kind.MEETING]


# ── list_inbox ──────────────────────────────────────────────────────────────


def test_list_inbox_only_unassigned_granola_rows() -> None:
    opp_id = _insert_opportunity()
    notes.create_note(opp_id, models.NoteCreate(title="assigned, not in inbox"))
    notes.create_note(
        None, models.NoteCreate(title="unassigned manual, wrong source, not in inbox")
    )
    granola_item, _created = notes.upsert_external_note(
        models.NoteCreate(
            kind=enums.Kind.MEETING,
            title="Granola meeting",
            source=enums.Source.GRANOLA,
            external_id="doc-1",
        )
    )

    inbox = notes.list_inbox()
    assert [item.id for item in inbox] == [granola_item.id]
    assert inbox[0].sync_status == enums.SyncStatus.UP_TO_DATE


def test_list_inbox_excludes_dismissed_unless_asked() -> None:
    note, _ = notes.upsert_external_note(
        models.NoteCreate(source=enums.Source.GRANOLA, external_id="doc-2")
    )
    notes.dismiss_note(note.id)

    assert notes.list_inbox() == []
    assert [i.id for i in notes.list_inbox(include_dismissed=True)] == [note.id]


# ── update_note (PATCH semantics) ────────────────────────────────────────────


def test_update_note_absent_field_untouched_explicit_null_clears() -> None:
    opp_id = _insert_opportunity()
    note = notes.create_note(opp_id, models.NoteCreate(title="original", body="body text"))

    # absent `body` -> left alone; explicit `title: None` -> cleared.
    updated = notes.update_note(note.id, models.NoteUpdate(title=None))
    assert updated is not None
    assert updated.title is None
    assert updated.body == "body text"


def test_update_note_attach_and_detach_via_opportunity_id() -> None:
    opp_id = _insert_opportunity()
    note = notes.create_note(None, models.NoteCreate(title="inbox item"))
    assert note.opportunity_id is None

    attached = notes.update_note(note.id, models.NoteUpdate(opportunity_id=opp_id))
    assert attached is not None
    assert attached.opportunity_id == opp_id

    detached = notes.update_note(note.id, models.NoteUpdate(opportunity_id=None))
    assert detached is not None
    assert detached.opportunity_id is None


def test_update_note_unknown_id_returns_none() -> None:
    assert notes.update_note(999_999, models.NoteUpdate(title="x")) is None


# ── delete_note ─────────────────────────────────────────────────────────────


def test_delete_note() -> None:
    note = notes.create_note(None, models.NoteCreate(title="to delete"))
    assert notes.delete_note(note.id) is True
    assert notes.get_note(note.id) is None
    assert notes.delete_note(note.id) is False


# ── dismiss_note ─────────────────────────────────────────────────────────────


def test_dismiss_note_is_idempotent() -> None:
    note = notes.create_note(None, models.NoteCreate(title="dismiss me"))
    first = notes.dismiss_note(note.id)
    second = notes.dismiss_note(note.id)
    assert first is not None and first.dismissed_at is not None
    assert second is not None and second.dismissed_at is not None


def test_dismiss_note_unknown_id_returns_none() -> None:
    assert notes.dismiss_note(999_999) is None


# ── attach_note ─────────────────────────────────────────────────────────────


def test_attach_note_to_existing_opportunity(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import opportunities as opportunities_service

    opp_id = _insert_opportunity("Acme")

    def fake_get_opportunity(opportunity_id: int) -> models.OpportunityOut | None:
        row = db.query_one("SELECT * FROM opportunities WHERE id = %s", (opportunity_id,))
        return models.OpportunityOut(**row) if row else None

    monkeypatch.setattr(opportunities_service, "get_opportunity", fake_get_opportunity)

    note, _ = notes.upsert_external_note(
        models.NoteCreate(source=enums.Source.GRANOLA, external_id="doc-3", title="meeting")
    )
    notes.dismiss_note(note.id)  # attach must un-dismiss it too

    result = notes.attach_note(note.id, models.NoteAttachRequest(opportunity_id=opp_id))
    assert result is not None
    assert result.created_opportunity is False
    assert result.note.opportunity_id == opp_id
    assert result.note.dismissed_at is None
    assert result.opportunity.id == opp_id


def test_attach_note_creates_new_opportunity(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import opportunities as opportunities_service

    def fake_create_opportunity(payload: models.OpportunityCreate) -> models.OpportunityOut:
        opp_id = _insert_opportunity(payload.company_name)
        row = db.query_one(
            "SELECT o.*, c.id AS c_id, c.name AS c_name FROM opportunities o "
            "LEFT JOIN companies c ON c.id = o.company_id WHERE o.id = %s",
            (opp_id,),
        )
        assert row is not None
        company = models.CompanyOut(id=row.pop("c_id"), name=row.pop("c_name"))
        return models.OpportunityOut(**row, company=company)

    monkeypatch.setattr(opportunities_service, "create_opportunity", fake_create_opportunity)

    note = notes.create_note(None, models.NoteCreate(title="Inbound ping"))
    result = notes.attach_note(
        note.id,
        models.NoteAttachRequest(new_opportunity=models.OpportunityCreate(company_name="NewCo")),
    )
    assert result is not None
    assert result.created_opportunity is True
    assert result.opportunity.company is not None
    assert result.opportunity.company.name == "NewCo"
    assert result.note.opportunity_id == result.opportunity.id


def test_attach_note_creates_new_opportunity_with_poc() -> None:
    """End-to-end (REAL create_opportunity, no monkeypatch): attaching an inbox note
    and creating a new opportunity with poc_name creates + links the primary POC.
    This is the Granola-sync half of PRD Amendment A."""
    from app.services import opportunities as opportunities_service

    note = notes.create_note(None, models.NoteCreate(title="Inbound ping"))
    result = notes.attach_note(
        note.id,
        models.NoteAttachRequest(
            new_opportunity=models.OpportunityCreate(
                company_name="Granola Co", poc_name="Sam Ortiz"
            )
        ),
    )
    assert result is not None
    assert result.created_opportunity is True
    assert result.opportunity.primary_contact_id is not None
    contacts = opportunities_service.list_contacts(result.opportunity.id)
    assert [c.name for c in contacts] == ["Sam Ortiz"]


def test_attach_note_unknown_note_returns_none() -> None:
    result = notes.attach_note(999_999, models.NoteAttachRequest(opportunity_id=1))
    assert result is None


def test_attach_note_unknown_opportunity_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import opportunities as opportunities_service

    monkeypatch.setattr(opportunities_service, "get_opportunity", lambda _id: None)

    note = notes.create_note(None, models.NoteCreate(title="x"))
    result = notes.attach_note(note.id, models.NoteAttachRequest(opportunity_id=999_999))
    assert result is None


# ── upsert_external_note ─────────────────────────────────────────────────────


def test_upsert_external_note_requires_external_id() -> None:
    with pytest.raises(ValueError):
        notes.upsert_external_note(models.NoteCreate(source=enums.Source.GRANOLA))


def test_upsert_external_note_creates_then_refreshes_on_a_newer_stamp() -> None:
    payload = models.NoteCreate(
        kind=enums.Kind.MEETING,
        title="First sync",
        ai_summary="first summary",
        source=enums.Source.GRANOLA,
        external_id="doc-42",
        source_updated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    note1, status1 = notes.upsert_external_note(payload)
    assert status1 is enums.SyncStatus.NEW
    assert note1.title == "First sync"

    newer = payload.model_copy(
        update={
            "title": "Upstream renamed this",
            "ai_summary": "rewritten summary",
            "source_updated_at": datetime(2026, 2, 1, tzinfo=UTC),
        }
    )
    note2, status2 = notes.upsert_external_note(newer)
    assert status2 is enums.SyncStatus.UPDATE_AVAILABLE
    assert note2.id == note1.id  # same row, not a duplicate
    assert note2.title == "Upstream renamed this"
    assert note2.ai_summary == "rewritten summary"
    # The stamp advanced WITH the content — this is what makes the badge resolve
    # instead of re-firing forever.
    assert note2.source_updated_at == datetime(2026, 2, 1, tzinfo=UTC)

    # Replaying the same stamp is now a no-op, so the badge falls back.
    note3, status3 = notes.upsert_external_note(newer)
    assert status3 is enums.SyncStatus.UP_TO_DATE
    assert note3.title == "Upstream renamed this"


def test_upsert_external_note_ignores_an_older_stamp() -> None:
    """Out-of-order delivery must not roll content backwards."""
    payload = models.NoteCreate(
        source=enums.Source.GRANOLA,
        external_id="doc-43",
        title="current",
        source_updated_at=datetime(2026, 2, 1, tzinfo=UTC),
    )
    notes.upsert_external_note(payload)

    stale = payload.model_copy(
        update={"title": "stale", "source_updated_at": datetime(2026, 1, 1, tzinfo=UTC)}
    )
    note, status = notes.upsert_external_note(stale)

    assert status is enums.SyncStatus.UP_TO_DATE
    assert note.title == "current"


def test_upsert_external_note_without_a_stamp_never_overwrites() -> None:
    """No `source_updated_at` = no evidence anything changed. Writing anyway
    would re-badge the row on every single run — the sticky-badge bug."""
    payload = models.NoteCreate(source=enums.Source.GRANOLA, external_id="doc-44", title="original")
    _, status1 = notes.upsert_external_note(payload)
    assert status1 is enums.SyncStatus.NEW

    note, status2 = notes.upsert_external_note(payload.model_copy(update={"title": "changed"}))
    assert status2 is enums.SyncStatus.UP_TO_DATE
    assert note.title == "original"


def test_upsert_external_note_refresh_leaves_human_owned_columns_alone() -> None:
    """The ownership split: Granola owns the content, the human owns the
    triage. A refresh must not detach, un-dismiss, re-file or re-kind a row."""
    opp_id = _insert_opportunity()
    contact = db.execute("INSERT INTO contacts (name) VALUES ('Dana') RETURNING id")
    assert contact is not None

    payload = models.NoteCreate(
        kind=enums.Kind.MEETING,
        title="before",
        body="notes I typed myself",
        meeting_type=enums.MeetingType.ZOOM,
        source=enums.Source.GRANOLA,
        external_id="doc-45",
        source_updated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    note, _ = notes.upsert_external_note(payload)
    db.execute(
        "UPDATE notes SET opportunity_id = %s, contact_id = %s, dismissed_at = now() WHERE id = %s",
        (opp_id, contact["id"], note.id),
    )

    refreshed, status = notes.upsert_external_note(
        payload.model_copy(
            update={"title": "after", "source_updated_at": datetime(2026, 2, 1, tzinfo=UTC)}
        )
    )

    assert status is enums.SyncStatus.UPDATE_AVAILABLE
    assert refreshed.title == "after"  # source-owned: refreshed
    assert refreshed.opportunity_id == opp_id  # human-owned: survived
    assert refreshed.contact_id == contact["id"]
    assert refreshed.dismissed_at is not None
    assert refreshed.kind == enums.Kind.MEETING
    # Not in the source-owned set: the mapper never populates these, so a
    # refresh must not blank what was typed in the UI.
    assert refreshed.body == "notes I typed myself"
    assert refreshed.meeting_type == enums.MeetingType.ZOOM


def test_upsert_external_note_never_resurrects_attach_or_dismiss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import opportunities as opportunities_service

    opp_id = _insert_opportunity()

    def fake_get_opportunity(opportunity_id: int) -> models.OpportunityOut | None:
        row = db.query_one("SELECT * FROM opportunities WHERE id = %s", (opportunity_id,))
        return models.OpportunityOut(**row) if row else None

    monkeypatch.setattr(opportunities_service, "get_opportunity", fake_get_opportunity)

    payload = models.NoteCreate(source=enums.Source.GRANOLA, external_id="doc-99")
    note, _ = notes.upsert_external_note(payload)
    notes.attach_note(note.id, models.NoteAttachRequest(opportunity_id=opp_id))

    note_again, status_again = notes.upsert_external_note(payload)
    assert status_again is enums.SyncStatus.UP_TO_DATE
    assert note_again.opportunity_id == opp_id  # still attached, not detached back to inbox

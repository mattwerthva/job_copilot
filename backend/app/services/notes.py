"""Notes AND meetings (single-table inheritance) + the ingest inbox.  OWNER: WP1.2.

FROZEN SIGNATURES (WP0.2) — fill the bodies, do not change names/args/returns.

"A meeting is a note with extra data" (PRD §2.5): one `notes` table, `kind`
discriminates. `opportunity_id IS NULL` means the row is an unassigned ingest
inbox item waiting for a human to attach it.

May import `services.opportunities` (attach → create-new-opportunity).
Must NOT import `services.timeline` or `services.granola`.
"""

from enum import Enum

from psycopg.types.json import Jsonb

from app.db import execute, query, query_one
from app.enums import Kind, Source
from app.models import (
    InboxItem,
    NoteAttachRequest,
    NoteAttachResult,
    NoteCreate,
    NoteOut,
    NoteUpdate,
)

# ── internal helpers ────────────────────────────────────────────────────────

_INSERT_COLUMNS = (
    "opportunity_id",
    "kind",
    "contact_id",
    "title",
    "body",
    "ai_summary",
    "occurred_at",
    "meeting_type",
    "attendees",
    "transcript",
    "source",
    "external_id",
    "source_updated_at",
)

_INSERT_SQL = f"""
    INSERT INTO notes ({", ".join(_INSERT_COLUMNS)})
    VALUES ({", ".join(f"%({col})s" for col in _INSERT_COLUMNS)})
"""


def _pg(value: object) -> object:
    """Coerce a Python value to something psycopg can bind directly.

    `StrEnum` members (Kind/Source/MeetingType) go through as their plain
    string `.value`; everything else passes through unchanged.
    """
    if isinstance(value, Enum):
        return value.value
    return value


def _validate_kind(payload: NoteCreate) -> None:
    """`kind='note'` must not carry meeting-only content (PRD §2.5)."""
    if payload.kind == Kind.NOTE and (
        payload.meeting_type is not None
        or payload.attendees is not None
        or payload.transcript is not None
    ):
        raise ValueError(
            "meeting-only fields (meeting_type, attendees, transcript) must be "
            "null when kind='note'"
        )


def _insert_params(opportunity_id: int | None, payload: NoteCreate) -> dict:
    attendees = (
        Jsonb([attendee.model_dump() for attendee in payload.attendees])
        if payload.attendees is not None
        else None
    )
    return {
        "opportunity_id": opportunity_id,
        "kind": _pg(payload.kind),
        "contact_id": payload.contact_id,
        "title": payload.title,
        "body": payload.body,
        "ai_summary": payload.ai_summary,
        "occurred_at": payload.occurred_at,
        "meeting_type": _pg(payload.meeting_type),
        "attendees": attendees,
        "transcript": payload.transcript,
        "source": _pg(payload.source),
        "external_id": payload.external_id,
        "source_updated_at": payload.source_updated_at,
    }


# ── reads ───────────────────────────────────────────────────────────────────


def get_note(note_id: int) -> NoteOut | None:
    """One `notes` row (note or meeting), or None."""
    row = query_one("SELECT * FROM notes WHERE id = %s", (note_id,))
    return NoteOut(**row) if row else None


def list_notes(
    opportunity_id: int | None,
    kind: Kind | None = None,
    include_dismissed: bool = False,
) -> list[NoteOut]:
    """Notes for one opportunity, effective-date DESC.

    Args:
        opportunity_id: an id, or None to list UNASSIGNED rows (the inbox).
        kind: optionally restrict to notes or meetings.
        include_dismissed: dismissed rows are hidden unless this is True.

    Effective date = `COALESCE(occurred_at, created_at)`. Ties break on `id DESC`.
    """
    where = [
        "opportunity_id IS NULL"
        if opportunity_id is None
        else "opportunity_id = %(opportunity_id)s"
    ]
    params: dict = {} if opportunity_id is None else {"opportunity_id": opportunity_id}
    if kind is not None:
        where.append("kind = %(kind)s")
        params["kind"] = _pg(kind)
    if not include_dismissed:
        where.append("dismissed_at IS NULL")

    sql = f"""
        SELECT * FROM notes
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(occurred_at, created_at) DESC, id DESC
    """
    rows = query(sql, params)
    return [NoteOut(**row) for row in rows]


def list_inbox(source: Source = Source.GRANOLA, include_dismissed: bool = False) -> list[InboxItem]:
    """`GET /api/granola/inbox` — unassigned ingest rows (PRD §6).

    Exactly: `SELECT * FROM notes WHERE opportunity_id IS NULL AND source=%s`,
    dismissed rows excluded unless asked for, effective-date DESC.

    `InboxItem.sync_status` is the badge the Sync screen renders. Read it from
    what the last sync recorded; a row nobody has re-synced is `up_to_date`.
    """
    where = ["opportunity_id IS NULL", "source = %(source)s"]
    params: dict = {"source": _pg(source)}
    if not include_dismissed:
        where.append("dismissed_at IS NULL")

    sql = f"""
        SELECT * FROM notes
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(occurred_at, created_at) DESC, id DESC
    """
    rows = query(sql, params)
    # WP1.4 correction (requirements/spike_findings_granola.md): `notes.sync_status`
    # is now a real persisted column (schema.sql), written by
    # `services.granola.sync()` after each item's categorization. This query
    # already does `SELECT *`, so `row["sync_status"]` rides along for free and
    # `InboxItem(**row)` picks it up directly — a row nobody has re-synced since
    # it landed keeps the column's DB default, 'up_to_date'.
    return [InboxItem(**row) for row in rows]


# ── writes ──────────────────────────────────────────────────────────────────


def create_note(opportunity_id: int | None, payload: NoteCreate) -> NoteOut:
    """Insert a manual note or meeting.

    `opportunity_id=None` lands it in the unassigned inbox (that is how ingest
    writers create rows). Validation: when `kind='note'`, the meeting-only
    fields (`meeting_type`, `attendees`, `transcript`) must be null — reject
    with a ValueError so the router can turn it into a 422.
    """
    _validate_kind(payload)
    params = _insert_params(opportunity_id, payload)
    row = execute(_INSERT_SQL + " RETURNING *", params)
    assert row is not None
    return NoteOut(**row)


def update_note(note_id: int, payload: NoteUpdate) -> NoteOut | None:
    """Partial update (`exclude_unset=True`). None if the id is unknown.

    Also the attach/detach path per PRD §6: setting `opportunity_id` attaches,
    setting it explicitly to null detaches back to the inbox.
    """
    data = payload.model_dump(exclude_unset=True)
    if not data:
        return get_note(note_id)

    set_clauses = []
    params: dict = {"id": note_id}
    for key, value in data.items():
        if key == "attendees":
            value = Jsonb(value) if value is not None else None
        else:
            value = _pg(value)
        set_clauses.append(f"{key} = %({key})s")
        params[key] = value

    sql = f"UPDATE notes SET {', '.join(set_clauses)} WHERE id = %(id)s RETURNING *"
    row = execute(sql, params)
    return NoteOut(**row) if row else None


def delete_note(note_id: int) -> bool:
    """Delete a note/meeting. True if a row was removed.

    Deleting a Granola row means the next sync re-creates it as NEW (the dedup
    key is gone). Use `dismiss_note` to make it stay gone.
    """
    row = execute("DELETE FROM notes WHERE id = %s RETURNING id", (note_id,))
    return row is not None


def attach_note(note_id: int, request: NoteAttachRequest) -> NoteAttachResult | None:
    """`POST /api/notes/{id}/attach` — the human-in-the-loop step (PRD §3).

    Exactly one of `request.opportunity_id` / `request.new_opportunity` is set
    (the model enforces it):
      * opportunity_id  → attach to that existing opportunity.
      * new_opportunity → `services.opportunities.create_opportunity` first,
                          then attach; `created_opportunity=True` in the result.

    Attaching also clears `dismissed_at`. Returns None if the note (or the
    target opportunity) does not exist. Do the whole thing in one transaction.

    Note: `services.opportunities.*` each manage their own short-lived
    connection (see `app/db.py`), so true cross-module transactional atomicity
    isn't available without changing the frozen `db.py`/`opportunities.py`
    contracts. This is sequential-but-safe: the note update only runs after the
    opportunity write succeeds.
    """
    from app.services import opportunities as opportunities_service

    note = get_note(note_id)
    if note is None:
        return None

    created_opportunity = False
    if request.new_opportunity is not None:
        opportunity = opportunities_service.create_opportunity(request.new_opportunity)
        created_opportunity = True
    else:
        opportunity = opportunities_service.get_opportunity(request.opportunity_id)
        if opportunity is None:
            return None

    row = execute(
        "UPDATE notes SET opportunity_id = %s, dismissed_at = NULL WHERE id = %s RETURNING *",
        (opportunity.id, note_id),
    )
    if row is None:
        # `assert` here would be stripped under `python -O`, turning this into
        # NoteOut(**None). The note existed at the top of this function, so a
        # miss means it was deleted concurrently.
        raise RuntimeError(f"note {note_id} disappeared during attach")
    return NoteAttachResult(
        note=NoteOut(**row),
        opportunity=opportunity,
        created_opportunity=created_opportunity,
    )


def dismiss_note(note_id: int) -> NoteOut | None:
    """`POST /api/notes/{id}/dismiss` — set `dismissed_at = now()`.

    The row stays in the DB (so re-sync still dedups on `(source, external_id)`
    and never resurrects it) but drops out of the inbox. Idempotent. None if the
    id is unknown.
    """
    row = execute("UPDATE notes SET dismissed_at = now() WHERE id = %s RETURNING *", (note_id,))
    return NoteOut(**row) if row else None


def upsert_external_note(payload: NoteCreate) -> tuple[NoteOut, bool]:
    """THE shared ingest write point. Returns `(note, created)`.

    Used by `services.granola` today and by the future email/LLM writers, so
    every ingest path dedups identically. Requires `payload.external_id` to be
    set; raises ValueError otherwise.

    Behaviour, keyed on the partial unique index `(source, external_id)`:
      * no matching row  → INSERT, return `(note, True)`.
      * matching row     → DO NOT overwrite the content. Return `(note, False)`.
                           MVP treats a newer upstream version as a *badge*, not
                           an overwrite (PRD §8; reconciliation is Phase 2).

    Never clears `opportunity_id` or `dismissed_at` on an existing row — a
    re-sync must not detach or un-dismiss anything a human already handled.
    """
    if not payload.external_id:
        raise ValueError("external_id is required for upsert_external_note")
    _validate_kind(payload)

    params = _insert_params(None, payload)
    # ON CONFLICT DO NOTHING is race-safe (two overlapping syncs can't double
    # insert) and, by construction, never touches opportunity_id/dismissed_at
    # on an existing row because it writes nothing at all on conflict.
    row = execute(
        _INSERT_SQL + " ON CONFLICT (source, external_id) WHERE external_id IS NOT NULL DO NOTHING"
        " RETURNING *",
        params,
    )
    if row is not None:
        return NoteOut(**row), True

    existing = query_one(
        "SELECT * FROM notes WHERE source = %(source)s AND external_id = %(external_id)s",
        {"source": params["source"], "external_id": params["external_id"]},
    )
    assert existing is not None
    return NoteOut(**existing), False

"""Read-only Granola ingest.  OWNER: WP1.4.

FROZEN SIGNATURES (WP0.2) — fill the bodies, do not change names/args/returns.

Granola is a ONE-WAY feed (PRD §2.2): we pull meeting artifacts and never write
back. That removes all sync-conflict complexity.

This module orchestrates; the HTTP details live in `app/granola_client.py`.
It writes every note's CONTENT through `services.notes.upsert_external_note`
(owned by WP1.2) rather than its own SQL, so every ingest path dedups
identically. Historically this module's docstring said the *only* SQL it owns
is the `sync_state` cursor — that is now additionally authorized to include
one small, explicit exception (see the CONTRACT CORRECTION note below).

Depends on SPIKE-1/SPIKE-2 (PRD §11) for the real payload shape — see
requirements/spike_findings_granola.md. Live calls gate on `granola_configured`.

CONTRACT CORRECTION (authorized): `notes.sync_status` is a new persisted TEXT
column (schema.sql), added because `InboxItem.sync_status` had nowhere to live
between requests — every `GET /granola/inbox` was recomputing a default instead
of showing the real badge. This module writes it with a single, explicit
`UPDATE notes SET sync_status = ...` per synced item (via `app.db.execute`),
*after* the content write goes through `upsert_external_note` — it never
substitutes for that shared insert/dedup path, and it never touches
`opportunity_id`/`dismissed_at`.
"""

from datetime import UTC, datetime, timedelta

from app import granola_client
from app.config import get_settings
from app.db import execute, query_one
from app.enums import Kind, Source, SyncStatus
from app.models import Attendee, GranolaSyncItem, GranolaSyncResult, NoteCreate
from app.services import notes as notes_service

_SKIPPED_NO_KEY = "GRANOLA_API_KEY not configured — sync skipped"


def get_last_synced_at() -> datetime | None:
    """Read the `sync_state` cursor for source='granola'. None on first run."""
    row = query_one(
        "SELECT last_synced_at FROM sync_state WHERE source = %s", (Source.GRANOLA.value,)
    )
    return row["last_synced_at"] if row else None


def set_last_synced_at(value: datetime) -> None:
    """Upsert the `sync_state` cursor for source='granola'."""
    execute(
        """
        INSERT INTO sync_state (source, last_synced_at, updated_at)
        VALUES (%(source)s, %(last_synced_at)s, now())
        ON CONFLICT (source) DO UPDATE
            SET last_synced_at = EXCLUDED.last_synced_at, updated_at = now()
        """,
        {"source": Source.GRANOLA.value, "last_synced_at": value},
    )


def _map_document(doc: dict) -> NoteCreate:
    """Map one raw Granola document (SPIKE-1/2 shape) to a `NoteCreate`.

    Field mappings confirmed by the spike:
      id                                    -> external_id (source='granola')
      updated_at                            -> source_updated_at (the sync cursor field)
      summary_text (falls back to markdown) -> ai_summary
      attendees                             -> attendees, straight into the JSONB column
      calendar_event.scheduled_start_time   -> occurred_at, else created_at
      transcript                            -> always NULL for Granola rows (never
                                                exposed by the public API, SPIKE-1)
    """
    attendees_raw = doc.get("attendees") or []
    attendees = [Attendee(name=a.get("name"), email=a.get("email")) for a in attendees_raw] or None

    calendar_event = doc.get("calendar_event")
    occurred_at = (
        calendar_event["scheduled_start_time"]
        if calendar_event and calendar_event.get("scheduled_start_time")
        else doc.get("created_at")
    )

    return NoteCreate(
        kind=Kind.MEETING,
        title=doc.get("title"),
        ai_summary=doc.get("summary_text") or doc.get("summary_markdown"),
        occurred_at=occurred_at,
        attendees=attendees,
        transcript=None,  # SPIKE-1: never exposed by the public API
        source=Source.GRANOLA,
        external_id=doc["id"],
        source_updated_at=doc.get("updated_at"),
    )


def sync(force_full: bool = False) -> GranolaSyncResult:
    """`POST /api/granola/sync` — pull recent meetings into the inbox (PRD §8).

    Steps:
      1. If no `grn_` key is configured, return a 200-shaped result with
         `skipped_reason` set and empty `items`. Never raise for a missing key.
      2. Cursor: `get_last_synced_at()`, or `now - granola_initial_lookback_days`
         when it is null / `force_full=True`. Record it as `cursor_from`.
      3. Fetch documents updated since the cursor via `granola_client`
         (paginating until exhausted).
      4. Map each document to a `NoteCreate` with `kind='meeting'`,
         `source='granola'`, `external_id=<granola doc id>`,
         `source_updated_at=<granola updated_at>`, and hand it to
         `services.notes.upsert_external_note`.
      5. Categorize each item (`enums.SyncStatus`):
           NEW              — inserted this run
           UPDATE_AVAILABLE — row existed and the Granola `updated_at` is newer
                              than the stored `source_updated_at`. MVP badges
                              only; it does NOT overwrite (Phase 2 reconciles).
           UP_TO_DATE       — row existed and is current
      6. Write `cursor_to` (the run start time) back to `sync_state` and return
         the tallied `GranolaSyncResult`.

    Idempotent: running twice in a row yields zero NEW and no duplicate rows.
    Latency caveat (PRD §8): Granola only exposes notes once it has generated a
    summary + transcript, so a just-ended meeting may not appear yet.
    """
    ran_at = datetime.now(UTC)

    if not granola_client.is_configured():
        return GranolaSyncResult(ran_at=ran_at, skipped_reason=_SKIPPED_NO_KEY)

    settings = get_settings()
    cursor_from = None if force_full else get_last_synced_at()
    if cursor_from is None:
        cursor_from = ran_at - timedelta(days=settings.granola_initial_lookback_days)

    try:
        documents = granola_client.list_documents(updated_since=cursor_from, limit=100)
    except granola_client.GranolaNotConfigured:
        # Defensive: is_configured() already gated this, but never let a race
        # (e.g. key removed mid-run) surface as a 5xx.
        return GranolaSyncResult(ran_at=ran_at, skipped_reason=_SKIPPED_NO_KEY)

    items: list[GranolaSyncItem] = []
    new_count = update_available_count = up_to_date_count = 0

    for doc in documents:
        payload = _map_document(doc)
        note, created = notes_service.upsert_external_note(payload)

        if created:
            status = SyncStatus.NEW
            new_count += 1
        else:
            # `note` here is the EXISTING stored row (upsert never overwrites on
            # conflict), so `note.source_updated_at` is the OLD stamp to compare
            # against what Granola reported this run.
            stored_updated_at = note.source_updated_at
            fetched_updated_at = payload.source_updated_at
            if (
                stored_updated_at is not None
                and fetched_updated_at is not None
                and fetched_updated_at > stored_updated_at
            ):
                status = SyncStatus.UPDATE_AVAILABLE
                update_available_count += 1
            else:
                status = SyncStatus.UP_TO_DATE
                up_to_date_count += 1

        execute("UPDATE notes SET sync_status = %s WHERE id = %s", (status.value, note.id))

        items.append(
            GranolaSyncItem(
                note_id=note.id,
                external_id=payload.external_id,
                title=note.title,
                occurred_at=note.occurred_at,
                source_updated_at=payload.source_updated_at,
                sync_status=status,
                opportunity_id=note.opportunity_id,
            )
        )

    set_last_synced_at(ran_at)

    return GranolaSyncResult(
        ran_at=ran_at,
        cursor_from=cursor_from,
        cursor_to=ran_at,
        fetched=len(documents),
        new_count=new_count,
        update_available_count=update_available_count,
        up_to_date_count=up_to_date_count,
        items=items,
    )

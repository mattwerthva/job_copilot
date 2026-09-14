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
from app.enums import (
    DEFAULT_SYNC_LOOKBACK,
    SYNC_LOOKBACK_DAYS,
    Kind,
    Source,
    SyncLookback,
    SyncStatus,
)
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


#: Granola's `speaker.attribution` -> the label written into the transcript.
_SPEAKER_LABELS = {"me": "Me", "them": "Them"}
_UNKNOWN_SPEAKER = "Unknown"


def render_transcript(segments: list[dict] | None) -> str | None:
    """Granola transcript segments -> readable text, or None if there is none.

    Segments are utterance-level (`{text, start_time, end_time, speaker}`) and
    often only a few words each — 185 of them for a 45-minute call. Two choices
    here, both aimed at the same target:

    * **Consecutive same-speaker segments are merged into one turn.** Raw
      segments break mid-sentence, which reads badly and, more importantly,
      chunks badly: the Phase 4 RAG source is this column, and an embedding of
      "Yeah." carries no signal. Merging produces turn-level paragraphs.
    * **Timestamps are dropped.** They would be ~40% of the stored bytes and
      pure noise for both reading and retrieval. `occurred_at` already anchors
      the meeting in time.

    `speaker` carries no names — only `attribution` (`me`/`them`), so labels
    are exactly "Me" and "Them" (2026-08-15 probe).
    """
    if not segments:
        return None

    turns: list[str] = []
    label: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            turns.append(f"{label}: {' '.join(buffer)}")

    for segment in segments:
        text = (segment.get("text") or "").strip()
        if not text:
            continue
        speaker = segment.get("speaker") or {}
        seg_label = _SPEAKER_LABELS.get(speaker.get("attribution"), _UNKNOWN_SPEAKER)
        if seg_label != label:
            flush()
            label, buffer = seg_label, [text]
        else:
            buffer.append(text)
    flush()

    return "\n\n".join(turns) or None


def leaf_folder(folder_membership: list[dict] | None) -> dict | None:
    """The most specific folder a note is filed under, or None.

    `folder_membership` is a note's folder plus its ancestors — for us that is
    the opportunity folder (`{company} - {POC}`) and its funnel-ish parent
    (`Jobs Active`, `Applied`, …). We want the leaf; the parent is ignored on
    purpose, because `opportunities.status` already owns pipeline stage and a
    second source of truth for it would only drift.

    ⚠️ Array position is NOT reliable. spike_findings_granola.md claimed
    `[leaf, ...ancestors]`; the 2026-08-15 probe found both orders in the same
    workspace:

        not_BNnVNTnVG0jNdl: [0] 'Jobs Active' (root)  [1] 'Northwind…'
        not_2pdq14maqzaWdi: [0] 'Initech - Dana Whitfield'   [1] 'Jobs Not Selected'

    Taking `[0]` would have filed three of four sampled notes under "Jobs
    Active" — a plausible-looking value, silently wrong. So derive it
    structurally instead: the leaf is the entry that no other entry claims as
    its parent. With a single entry that is trivially the entry itself.
    """
    if not folder_membership:
        return None

    parent_ids = {f.get("parent_folder_id") for f in folder_membership}
    leaves = [f for f in folder_membership if f.get("id") not in parent_ids]
    # A cycle or an unexpected shape shouldn't lose the folder entirely; fall
    # back to the deepest-looking entry (one that has a parent) or the first.
    if not leaves:
        leaves = [f for f in folder_membership if f.get("parent_folder_id")] or folder_membership
    return leaves[0]


def _map_document(doc: dict) -> NoteCreate:
    """Map one raw Granola document to a `NoteCreate`.

    Field mappings (re-verified live 2026-09-14):
      id                                        -> external_id (source='granola')
      updated_at                                -> source_updated_at (the cursor field)
      summary_markdown (falls back to _text)    -> ai_summary
      private_notes_markdown                    -> body
      attendees                                 -> attendees, straight into JSONB
      calendar_event.scheduled_start_time       -> occurred_at, else created_at
      transcript segments                       -> transcript, rendered to text
      folder_membership LEAF                    -> external_folder_id / _name
      web_url                                   -> web_url

    `summary_markdown` is preferred over `summary_text`: they are the same
    content, but `_text` is `_markdown` with the markup stripped, losing the
    headings and bullets Granola's summariser produces. Keeping the structure
    helps both the UI and the eventual RAG chunker.

    `private_notes_markdown` IS WHAT THE HUMAN TYPED, and it did not exist when
    this mapper was written. The 2026-08-15 spike recorded "no raw user-typed
    text" as a finding about the API of that date and said to re-check; on
    2026-09-14 the payload carries `private_notes_*`, so `body` is no longer
    null. `_markdown` over `_text` for the same reason as the summary.

    THE DISTINCTION THAT MAKES THIS WORTH INGESTING: `ai_summary` is Granola's
    REWRITE of this field. A URL or a pasted job description survives the
    rewrite only if the summariser chose to keep it — measured across 60 notes,
    12 carried a URL that appears in the private notes and nowhere in the
    summary. Those were unreachable by anything downstream.

    Ingesting a field late leaves every existing row stale in a way
    `source_updated_at` cannot express, because Granola's copy never changed.
    The recovery path is `sync(force_refresh=True, lookback=EVERYTHING)` — the
    same one transcripts and folders needed, for the same reason.
    """
    attendees_raw = doc.get("attendees") or []
    attendees = [Attendee(name=a.get("name"), email=a.get("email")) for a in attendees_raw] or None

    calendar_event = doc.get("calendar_event")
    occurred_at = (
        calendar_event["scheduled_start_time"]
        if calendar_event and calendar_event.get("scheduled_start_time")
        else doc.get("created_at")
    )

    folder = leaf_folder(doc.get("folder_membership"))

    return NoteCreate(
        kind=Kind.MEETING,
        title=doc.get("title"),
        body=doc.get("private_notes_markdown") or doc.get("private_notes_text"),
        ai_summary=doc.get("summary_markdown") or doc.get("summary_text"),
        occurred_at=occurred_at,
        attendees=attendees,
        transcript=render_transcript(doc.get("transcript")),
        source=Source.GRANOLA,
        external_id=doc["id"],
        source_updated_at=doc.get("updated_at"),
        external_folder_id=folder.get("id") if folder else None,
        external_folder_name=folder.get("name") if folder else None,
        web_url=doc.get("web_url"),
    )


def _resolve_cursor_from(lookback: SyncLookback, ran_at: datetime) -> datetime | None:
    """Turn a lookback-dial setting into the `updated_after` bound to request.

    `None` means "no filter at all" (EVERYTHING) — the recovery setting.
    """
    if lookback is SyncLookback.EVERYTHING:
        return None

    days = SYNC_LOOKBACK_DAYS.get(lookback)
    if days is not None:
        return ran_at - timedelta(days=days)

    # SINCE_LAST_SYNC: the stored cursor, or the initial lookback on a first run.
    stored = get_last_synced_at()
    if stored is not None:
        return stored
    return ran_at - timedelta(days=get_settings().granola_initial_lookback_days)


def _next_cursor(payloads: list[NoteCreate]) -> datetime | None:
    """The cursor to store after a run: newest `updated_at` received − overlap.

    Derived from the DATA, never from the local wall clock. The old code stored
    the run's start time, which is a one-way ratchet measured on a different
    clock than the `updated_at` values it gets compared against: anything behind
    it — a note updated mid-run, a note the cursor skipped past, plain clock
    skew — became permanently unreachable, because the cursor only ever moved
    forward. Basing it on what we actually received makes the cursor a fact
    about the feed instead of a guess about time.

    Returns `None` when the run received nothing datable, in which case the
    caller must leave the stored cursor alone: a zero-document run is not
    evidence that we are caught up to *now*.

    Note this deliberately does NOT ratchet forward. A wide lookback whose
    newest note is old will pull the cursor backwards, and that is fine — the
    upsert is idempotent and re-fetching cannot un-attach or un-dismiss
    anything, so the only cost of overlap is a few seconds.
    """
    stamps = [p.source_updated_at for p in payloads if p.source_updated_at is not None]
    if not stamps:
        return None
    overlap = timedelta(minutes=get_settings().granola_cursor_overlap_minutes)
    return max(stamps) - overlap


def sync(
    lookback: SyncLookback = DEFAULT_SYNC_LOOKBACK,
    force_refresh: bool = False,
) -> GranolaSyncResult:
    """`POST /api/granola/sync` — pull recent meetings into the inbox (PRD §8).

    Steps:
      1. If no `grn_` key is configured, return a 200-shaped result with
         `skipped_reason` set and empty `items`. Never raise for a missing key.
      2. Resolve the lookback dial to an `updated_after` bound (`cursor_from`):
         the stored cursor, a fixed window, or `None` for "everything".
      3. Fetch documents updated since that bound via `granola_client`
         (paginating until exhausted).
      4. Map each document to a `NoteCreate` with `kind='meeting'`,
         `source='granola'`, `external_id=<granola doc id>`,
         `source_updated_at=<granola updated_at>`, and hand it to
         `services.notes.upsert_external_note`.
      5. Categorize each item — the upsert reports it (`enums.SyncStatus`):
           NEW              — inserted this run
           UPDATE_AVAILABLE — row existed, Granola's `updated_at` was newer, and
                              the Granola-owned columns were REFRESHED from it.
                              The badge is a "this changed upstream" marker that
                              now resolves: the stamp advanced with the write, so
                              the next sync sees them equal and says UP_TO_DATE.
           UP_TO_DATE       — row existed and is current; nothing was written
      6. Store `cursor_to` — the newest `updated_at` received minus a small
         overlap (`_next_cursor`) — and return the tallied `GranolaSyncResult`.
         A run that received nothing leaves the stored cursor untouched.

    `force_refresh=True` rewrites every fetched row's source-owned columns even
    when Granola reports nothing new. That is the recovery path for a field WE
    started ingesting late (transcripts, folders): those rows are stale in a way
    `source_updated_at` cannot express, since Granola's copy never changed.
    Pair it with `lookback=EVERYTHING` for a full re-ingest. Human-owned columns
    are still never touched, so it is safe to run at any time.

    Idempotent: running twice in a row yields zero NEW and no duplicate rows.
    Latency caveat (PRD §8): Granola only exposes notes once it has generated a
    summary + transcript, so a just-ended meeting may not appear yet.
    """
    ran_at = datetime.now(UTC)

    if not granola_client.is_configured():
        return GranolaSyncResult(ran_at=ran_at, skipped_reason=_SKIPPED_NO_KEY)

    cursor_from = _resolve_cursor_from(lookback, ran_at)

    try:
        documents = granola_client.list_documents(updated_since=cursor_from, limit=100)
    except granola_client.GranolaNotConfigured:
        # Defensive: is_configured() already gated this, but never let a race
        # (e.g. key removed mid-run) surface as a 5xx.
        return GranolaSyncResult(ran_at=ran_at, skipped_reason=_SKIPPED_NO_KEY)

    items: list[GranolaSyncItem] = []
    payloads: list[NoteCreate] = []
    new_count = update_available_count = up_to_date_count = 0

    for doc in documents:
        payload = _map_document(doc)
        payloads.append(payload)
        # The upsert now decides the category, because it is the thing that
        # writes: the row it hands back already carries the refreshed stamp, so
        # comparing stamps out here could no longer tell a refresh from a no-op.
        note, status = notes_service.upsert_external_note(payload, force_refresh=force_refresh)

        if status is SyncStatus.NEW:
            new_count += 1
        elif status is SyncStatus.UPDATE_AVAILABLE:
            update_available_count += 1
        else:
            up_to_date_count += 1

        # `IS DISTINCT FROM` so an unchanged badge is not rewritten. Without it
        # every row takes an UPDATE on every sync, and the `notes_set_updated_at`
        # trigger bumps `updated_at` — leaving the whole table looking freshly
        # modified after any sync, and `updated_at` unable to answer "when did
        # this note actually change?".
        execute(
            "UPDATE notes SET sync_status = %s WHERE id = %s AND sync_status IS DISTINCT FROM %s",
            (status.value, note.id, status.value),
        )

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

    cursor_to = _next_cursor(payloads)
    if cursor_to is not None:
        set_last_synced_at(cursor_to)
    else:
        # Nothing datable came back — report the cursor that is still stored,
        # rather than pretending this run advanced anything.
        cursor_to = get_last_synced_at()

    return GranolaSyncResult(
        ran_at=ran_at,
        cursor_from=cursor_from,
        cursor_to=cursor_to,
        fetched=len(documents),
        new_count=new_count,
        update_available_count=update_available_count,
        up_to_date_count=up_to_date_count,
        items=items,
    )

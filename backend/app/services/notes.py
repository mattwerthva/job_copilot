"""Notes AND meetings (single-table inheritance) + the ingest inbox.  OWNER: WP1.2.

FROZEN SIGNATURES (WP0.2) — fill the bodies, do not change names/args/returns.

"A meeting is a note with extra data" (PRD §2.5): one `notes` table, `kind`
discriminates. `opportunity_id IS NULL` means the row is an unassigned ingest
inbox item waiting for a human to attach it.

May import `services.opportunities` (attach → create-new-opportunity).
Must NOT import `services.timeline` or `services.granola`.
"""

from enum import Enum
from typing import Any

from psycopg.types.json import Jsonb

from app.db import execute, query, query_one
from app.enums import Kind, Source, SyncStatus
from app.foldername import parse_folder_name
from app.models import (
    FolderMatch,
    FolderPrefill,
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
    "external_folder_id",
    "external_folder_name",
    "web_url",
)

_INSERT_SQL = f"""
    INSERT INTO notes ({", ".join(_INSERT_COLUMNS)})
    VALUES ({", ".join(f"%({col})s" for col in _INSERT_COLUMNS)})
"""

#: Columns an external writer OWNS: it produced them, so a newer upstream
#: version replaces what we hold (requirements/granola_sync_fix.md §4).
#:
#: `meeting_type` is deliberately ABSENT. No ingest writer populates it —
#: `services.granola._map_document` leaves it null — so listing it here would
#: write NULL over anything a human typed in the UI on every refresh. A writer
#: that starts populating one adds it here at that point.
#:
#: `body` WAS absent for exactly that reason and is now here, because that
#: condition changed: Granola's payload grew `private_notes_markdown` and the
#: mapper reads it. This is the "adds it here at that point" case, arriving as
#: predicted. The consequence is the one the rule exists to make deliberate —
#: a Granola-sourced note's body now belongs to Granola, so a re-sync replaces
#: it. Manual notes are unaffected: they have no `external_id`, so the partial
#: unique index means this upsert never matches them.
#:
#: `opportunity_id`, `dismissed_at`, `contact_id` and `kind` are the human's and
#: are never in this list.
_EXTERNAL_OWNED_COLUMNS = (
    "title",
    "body",
    "ai_summary",
    "occurred_at",
    "attendees",
    "transcript",
    "source_updated_at",
    # The source decides where its own note is filed, so a folder move or
    # rename upstream should follow through on the next sync.
    "external_folder_id",
    "external_folder_name",
    "web_url",
)

_UPSERT_HEAD = (
    _INSERT_SQL
    + " ON CONFLICT (source, external_id) WHERE external_id IS NOT NULL"
    + " DO UPDATE SET "
    + ", ".join(f"{col} = EXCLUDED.{col}" for col in _EXTERNAL_OWNED_COLUMNS)
)
_RETURNING = " RETURNING *, (xmax = 0) AS inserted"

# Refresh only when the incoming stamp is newer, or when we hold none at all.
# No stamp incoming = no evidence anything changed, so write nothing.
_UPSERT_SQL = (
    _UPSERT_HEAD
    + """
        WHERE EXCLUDED.source_updated_at IS NOT NULL
          AND (
            notes.source_updated_at IS NULL
            OR EXCLUDED.source_updated_at > notes.source_updated_at
          )
"""
    + _RETURNING
)

# `force_refresh`: same write, no stamp gate.
#
# Needed because the gate can't see OUR OWN schema changing. When we start
# ingesting a field we previously ignored — transcripts here, folders next,
# whatever Phase 4 adds — every already-stored row is stale in a way no
# comparison of `source_updated_at` can detect: Granola's copy never changed,
# ours simply never had the data. Without this, those rows stay empty until a
# human edits each note in Granola to bump its stamp.
_UPSERT_FORCE_SQL = _UPSERT_HEAD + _RETURNING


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
        "external_folder_id": payload.external_folder_id,
        "external_folder_name": payload.external_folder_name,
        "web_url": payload.web_url,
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
    matches = _folder_matches_for(rows)
    # WP1.4 correction (requirements/spike_findings_granola.md): `notes.sync_status`
    # is now a real persisted column (schema.sql), written by
    # `services.granola.sync()` after each item's categorization. This query
    # already does `SELECT *`, so `row["sync_status"]` rides along for free and
    # `InboxItem(**row)` picks it up directly — a row nobody has re-synced since
    # it landed keeps the column's DB default, 'up_to_date'.
    return [
        InboxItem(
            **row,
            folder_matches=matches.get(row["external_folder_id"], []),
            folder_prefill=_prefill_from(row["external_folder_name"]),
        )
        for row in rows
    ]


def _prefill_from(folder_name: str | None) -> FolderPrefill | None:
    """Company / role / POC read off the folder name, or None when it says nothing."""
    parts = parse_folder_name(folder_name)
    if not (parts.company or parts.job_title or parts.poc_name):
        return None
    return FolderPrefill(
        company_name=parts.company, job_title=parts.job_title, poc_name=parts.poc_name
    )


def _folder_matches_for(rows: list[dict]) -> dict[str, list[FolderMatch]]:
    """Opportunities already filed under each of these notes' folders.

    One query for the whole inbox rather than one per row — the Sync screen shows
    every unassigned note at once, and this is the join that would otherwise be
    an N+1 the moment the inbox grows.

    Returns a LIST per folder id. Folder → opportunity is not one-to-one
    (migration 0006): a catch-all folder in this database holds three roles.
    """
    folder_ids = {row["external_folder_id"] for row in rows if row["external_folder_id"]}
    if not folder_ids:
        return {}

    matched = query(
        """
        SELECT o.id, o.external_folder_id, o.status, o.job_title,
               co.name AS company_name, c.name AS poc_name
        FROM opportunities o
        LEFT JOIN companies co ON co.id = o.company_id
        LEFT JOIN contacts c ON c.id = o.primary_contact_id
        WHERE o.external_folder_id = ANY(%(folder_ids)s)
        ORDER BY o.updated_at DESC, o.id DESC
        """,
        {"folder_ids": list(folder_ids)},
    )

    out: dict[str, list[FolderMatch]] = {}
    for row in matched:
        out.setdefault(row["external_folder_id"], []).append(
            FolderMatch(
                opportunity_id=row["id"],
                label=_opportunity_label(row),
                status=row["status"],
            )
        )
    return out


def _opportunity_label(row: dict) -> str:
    """The `{company} - {POC}` label, the same shape the grid shows.

    Built here rather than in the frontend because the proposal is a sentence
    ("file this under X?") and X has to be legible on its own. Unknown employer
    renders "TBD" — the one place the backend prints that word, and only because
    this string is prose rather than a field.
    """
    company = (row.get("company_name") or "TBD").strip()
    poc = (row.get("poc_name") or "").strip()
    label = f"{company} - {poc}" if poc else company
    title = (row.get("job_title") or "").strip()
    return f"{label} ({title})" if title else label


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

    _learn_folder_mapping(note, opportunity.id)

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


def _learn_folder_mapping(note: NoteOut, opportunity_id: int) -> None:
    """Record that this note's folder belongs to this opportunity.

    The mapping is LEARNED from the human's attach rather than guessed. Nothing
    was backfilled in migration 0006 for exactly this reason: inferring it from
    where notes already sit would have recorded the duplicate-opportunity
    mistakes in this database as though they were decisions.

    Only fills an EMPTY `external_folder_id`, never overwrites one. If an
    opportunity already remembers a folder, a note from a different folder being
    filed here is a deliberate exception (a catch-all folder, a conversation that
    moved) — not a correction to be applied silently. Under-learning costs one
    extra click next sync; over-learning silently redirects future notes.
    """
    if not note.external_folder_id:
        return
    execute(
        """
        UPDATE opportunities
           SET external_folder_id = %(folder_id)s
         WHERE id = %(id)s AND external_folder_id IS NULL
        """,
        {"folder_id": note.external_folder_id, "id": opportunity_id},
    )


def dismiss_note(note_id: int) -> NoteOut | None:
    """`POST /api/notes/{id}/dismiss` — set `dismissed_at = now()`.

    The row stays in the DB (so re-sync still dedups on `(source, external_id)`
    and never resurrects it) but drops out of the inbox. Idempotent. None if the
    id is unknown.
    """
    row = execute("UPDATE notes SET dismissed_at = now() WHERE id = %s RETURNING *", (note_id,))
    return NoteOut(**row) if row else None


def mark_extracted(note_id: int, prompt_version: int) -> None:
    """Stamp `extracted_at` / `extraction_version` (migration 0007).

    THE PROCESSING-STATE COLUMN, and it versions the PROMPT rather than the
    note. Notes are effectively immutable once synced; prompts are what
    iterate, so a gate that only watched the note could never see our own
    pipeline change and would report every note as done forever. Same lesson as
    Granola's `force_refresh`, one layer up.

    What it buys: "what still needs processing?" is a query —
    `WHERE extraction_version IS NULL OR extraction_version < :current` — which
    is what makes Commit 3's bulk pass resumable instead of all-or-nothing.

    Owned by this module because it writes `notes`; called from
    `services.proposals`, which owns the extraction loop but not this table.
    """
    execute(
        "UPDATE notes SET extracted_at = now(), extraction_version = %s WHERE id = %s",
        (prompt_version, note_id),
    )


def needing_extraction(
    prompt_version: int,
    *,
    limit: int | None = None,
    note_ids: list[int] | None = None,
    opportunity_ids: list[int] | None = None,
) -> list[dict]:
    """The notes the bulk pass still has to process. THE RESUMABILITY QUERY.

    "What still needs processing?" is a query rather than a guess because
    `mark_extracted` above stamps `extraction_version` LAST, after that note's
    proposals are committed. So this returns exactly the remaining work at any
    moment — after a clean run, after a crash, after a batch half-completed —
    with no progress file that could disagree with the database.

    `IS NULL OR <`, deliberately not `<>`: rolling the prompt version BACK
    (v3 is bad, return to v2) should not re-process everything at v3. Only work
    that has not seen the current version or better is outstanding.

    ORDER BY is the REVIEW order, not the run order — batch results come back
    unordered anyway. Chronological within each opportunity, because an
    opportunity's facts arrive in layers and yield tracks the note's STAGE
    rather than its size (`phase_b_plan.md`, Commit 3: an 85K technical
    interview yielded one field where a 14K recruiter screen yielded six).
    Read as a progression, a quiet late note is the model correctly declining
    to invent what the conversation does not say. Read as a flat list, it looks
    like a broken prompt — and "fixing" a working prompt spends the review
    attention the whole human gate is built to protect.

    `note_ids` / `opportunity_ids` narrow the selection for a rehearsal run;
    both still respect the version gate, so a rehearsal never re-processes what
    it already did.
    """
    filters = ["(n.extraction_version IS NULL OR n.extraction_version < %(prompt_version)s)"]
    params: dict[str, Any] = {"prompt_version": prompt_version}

    if note_ids is not None:
        filters.append("n.id = ANY(%(note_ids)s)")
        params["note_ids"] = list(note_ids)
    if opportunity_ids is not None:
        filters.append("n.opportunity_id = ANY(%(opportunity_ids)s)")
        params["opportunity_ids"] = list(opportunity_ids)

    sql = f"""
        SELECT n.*
        FROM notes n
        WHERE {" AND ".join(filters)}
        ORDER BY n.opportunity_id NULLS LAST, n.occurred_at ASC NULLS LAST, n.id ASC
    """
    if limit is not None:
        sql += " LIMIT %(limit)s"
        params["limit"] = limit

    return query(sql, params)


def rows_by_ids(note_ids: list[int]) -> dict[int, dict]:
    """Raw `notes` rows keyed by id — the shape the extraction pipeline reads.

    Raw rows rather than `NoteOut` because `services.extract` composes its
    prompt with `note.get(...)`, and ONE query rather than N because the bulk
    pass's recovery path can be asking about ninety of them at once.
    """
    rows = query("SELECT * FROM notes WHERE id = ANY(%(ids)s)", {"ids": list(note_ids)})
    return {row["id"]: row for row in rows}


def upsert_external_note(
    payload: NoteCreate, force_refresh: bool = False
) -> tuple[NoteOut, SyncStatus]:
    """THE shared ingest write point. Returns `(note, status)`.

    `force_refresh=True` skips the "is the incoming stamp newer?" gate and
    rewrites the source-owned columns unconditionally. Use it when *we* started
    ingesting a field we previously dropped, which no stamp comparison can
    detect — see `_UPSERT_FORCE_SQL`. It still never touches a human-owned
    column, so a forced re-ingest cannot detach or un-dismiss anything.

    Used by `services.granola` today and by the future email/LLM writers, so
    every ingest path dedups identically. Requires `payload.external_id` to be
    set; raises ValueError otherwise.

    Behaviour, keyed on the partial unique index `(source, external_id)`:
      * no matching row       → INSERT             → `SyncStatus.NEW`
      * row exists, newer     → refresh the columns the source owns
                                                   → `SyncStatus.UPDATE_AVAILABLE`
      * row exists, not newer → write nothing      → `SyncStatus.UP_TO_DATE`

    "Newer" means the incoming `source_updated_at` is non-null AND either beats
    the stored one or the stored one is null. A writer that reports no stamp at
    all therefore never overwrites — we have no evidence its content changed,
    and re-badging it every run is exactly the sticky-badge bug this replaces.

    CONTRACT CORRECTION (authorized, requirements/granola_sync_fix.md §4): this
    used to be `ON CONFLICT DO NOTHING`, returning `(note, created: bool)` with
    the existing row untouched. Sync then compared stamps and set a badge —
    detection worked, the write never happened, and because the stored stamp was
    never advanced either, the badge re-fired forever with no way to resolve. The
    return is now three-state because the caller can no longer derive it: the
    returned row already carries the NEW stamp, so only the statement that did
    the write knows what happened.

    Column ownership on refresh:
      * the SOURCE owns `_EXTERNAL_OWNED_COLUMNS` — it produced them.
      * the HUMAN owns `opportunity_id`, `dismissed_at`, `contact_id`, `kind`.
        A re-sync must never detach, un-dismiss, or re-file anything a human
        already handled — there are tests pinning exactly that.
    """
    if not payload.external_id:
        raise ValueError("external_id is required for upsert_external_note")
    _validate_kind(payload)

    params = _insert_params(None, payload)
    # One statement, so two overlapping syncs can neither double-insert nor
    # interleave a read-then-write. When the DO UPDATE guard fails, Postgres
    # returns NO row at all — that absence is how UP_TO_DATE is detected.
    # (The forced variant has no guard, so it always returns a row.)
    row = execute(_UPSERT_FORCE_SQL if force_refresh else _UPSERT_SQL, params)

    if row is not None:
        # `xmax = 0` distinguishes a fresh INSERT from a conflict-UPDATE: on an
        # inserted tuple no transaction has superseded it yet, so its xmax is 0.
        inserted = row.pop("inserted")
        status = SyncStatus.NEW if inserted else SyncStatus.UPDATE_AVAILABLE
        return NoteOut(**row), status

    existing = query_one(
        "SELECT * FROM notes WHERE source = %(source)s AND external_id = %(external_id)s",
        {"source": params["source"], "external_id": params["external_id"]},
    )
    assert existing is not None
    return NoteOut(**existing), SyncStatus.UP_TO_DATE

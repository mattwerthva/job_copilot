"""Stored prep briefs — every one written, and what it was written from.

`brief.py` stays a pure function of the database (assemble, render); this module
is the record of what came out of it. The router opens a row when the stream
starts, closes it when the stream ends, and the opportunity page reads the
latest completed one back instead of paying for a new one on every visit.

THE FINGERPRINT IS WHAT MAKES A STORED BRIEF HONEST. Each row records an md5 of
every note it read, computed in SQL by `_FINGERPRINT` — the one expression both
the write and the staleness check use, so they cannot disagree about what
"changed" means. Reading a brief back recomputes it against the notes attached
now and reports the difference (`BriefChanges`). A brief built before two new
conversations says so, rather than passing for current.
"""

from collections.abc import Mapping

from psycopg.types.json import Jsonb

from app.db import execute, query
from app.enums import BriefStatus
from app.models import AssembledContext, BriefChanges, BriefOut

#: The text of a note as the brief renders it. Unit separator between fields so
#: moving text from one field to the next still changes the hash.
_FINGERPRINT = """
    md5(concat_ws(chr(31),
        coalesce(n.title, ''), coalesce(n.occurred_at::text, ''),
        coalesce(n.meeting_type, ''), coalesce(n.ai_summary, ''),
        coalesce(n.body, ''), coalesce(n.transcript, '')))
"""

#: Attached, undismissed — the same set `brief._load_notes` reads.
_CURRENT_NOTES = f"""
    SELECT n.id, {_FINGERPRINT} AS fingerprint
    FROM notes n
    WHERE n.opportunity_id = %(opp)s AND n.dismissed_at IS NULL
"""


def _current_fingerprints(opportunity_id: int) -> dict[str, str]:
    rows = query(_CURRENT_NOTES, {"opp": opportunity_id})
    return {str(r["id"]): r["fingerprint"] for r in rows}


def open_brief(ctx: AssembledContext, estimated_tokens: int) -> int:
    """Insert a `running` row for a brief about to be streamed. Returns its id.

    Fingerprints are taken from the database now, for the notes `ctx` holds —
    the instant the context was assembled, near enough for a human-paced edit.
    """
    opportunity_id = ctx.opportunity.id
    read = {str(n.id) for n in ctx.notes}
    fingerprints = {k: v for k, v in _current_fingerprints(opportunity_id).items() if k in read}
    row = execute(
        """
        INSERT INTO briefs
            (opportunity_id, note_fingerprints, email_ids, dropped_transcripts, estimated_tokens)
        VALUES (%(opp)s, %(fp)s, %(emails)s, %(dropped)s, %(est)s)
        RETURNING id
        """,
        {
            "opp": opportunity_id,
            "fp": Jsonb(fingerprints),
            "emails": [e.id for e in ctx.emails],
            "dropped": ctx.dropped_transcripts,
            "est": estimated_tokens,
        },
    )
    return row["id"]


def finish_brief(
    brief_id: int,
    status: BriefStatus,
    text: str,
    usage: Mapping[str, object] | None = None,
    error: str | None = None,
) -> None:
    """Close a row with its terminal state. Partial text is kept on an error:
    it is what was paid for, and what the reader saw before it stopped."""
    usage = usage or {}
    execute(
        """
        UPDATE briefs SET
            status = %(status)s, text = %(text)s, error = %(error)s, finished_at = now(),
            model = %(model)s,
            input_tokens = %(in)s, output_tokens = %(out)s,
            cache_read_input_tokens = %(cr)s, cache_creation_input_tokens = %(cw)s
        WHERE id = %(id)s
        """,
        {
            "id": brief_id,
            "status": status.value,
            "text": text,
            "error": error,
            "model": usage.get("model"),
            "in": usage.get("input_tokens"),
            "out": usage.get("output_tokens"),
            "cr": usage.get("cache_read_input_tokens"),
            "cw": usage.get("cache_creation_input_tokens"),
        },
    )


def _changes(read: dict[str, str], email_ids: list[int], now: dict[str, str], emails_now: set[int]):
    return BriefChanges(
        notes_added=sum(1 for k in now if k not in read),
        notes_changed=sum(1 for k, v in now.items() if k in read and read[k] != v),
        notes_removed=sum(1 for k in read if k not in now),
        emails_added=len(emails_now - set(email_ids)),
    )


def list_briefs(opportunity_id: int) -> list[BriefOut]:
    """Every brief for one opportunity, newest first, each with what has
    changed since it was written."""
    rows = query(
        """
        SELECT * FROM briefs WHERE opportunity_id = %(opp)s
        ORDER BY created_at DESC, id DESC
        """,
        {"opp": opportunity_id},
    )
    if not rows:
        return []
    now = _current_fingerprints(opportunity_id)
    emails = query("SELECT id FROM emails WHERE opportunity_id = %(opp)s", {"opp": opportunity_id})
    emails_now = {r["id"] for r in emails}
    return [
        BriefOut(
            **{k: v for k, v in r.items() if k not in ("note_fingerprints", "email_ids")},
            notes_read=len(r["note_fingerprints"]),
            emails_read=len(r["email_ids"]),
            changes_since=_changes(r["note_fingerprints"], r["email_ids"], now, emails_now),
        )
        for r in rows
    ]

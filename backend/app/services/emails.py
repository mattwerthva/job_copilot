"""Manually-logged emails.

This module must NOT import any sibling service module.

Manual rows and Gmail rows share the table. The sync (`gmail_sync`) writes
Gmail rows; this module is the HUMAN side of their lifecycle (ingest I3, plan
D3): the triage list, assign, mark personal, ignore a sender. Every write here
is a person's decision, so it sets `triage_status` to one the sync never
changes (`assigned`, `personal`), or to `unrouted` when a person detaches.
"""

from app.db import execute, query, query_one, transaction
from app.enums import MatchMethod, TriageStatus
from app.models import EmailCreate, EmailOut, EmailUpdate

_COLUMNS = (
    "id, opportunity_id, contact_id, from_addr, subject, body, notes, "
    "occurred_at, source, external_id, created_at, thread_id, from_name, to_addrs, "
    "snippet, is_bulk, triage_status, match_method, body_fetched_at"
)

#: A tombstone keeps `source`, `external_id` and its status. Everything that
#: says anything about the message goes, so "personal" stores nothing personal.
_ERASE = """
    opportunity_id = NULL, contact_id = NULL, from_addr = NULL, from_name = NULL,
    to_addrs = '{}', subject = NULL, snippet = NULL, body = NULL, notes = NULL,
    labels = '{}', is_bulk = false, thread_id = NULL, message_id_header = NULL,
    references_header = NULL, occurred_at = NULL, match_method = NULL,
    body_fetched_at = NULL, triaged_at = now()
"""


class Tombstoned(Exception):
    """The row was marked personal or filtered; there is nothing left to place."""


def get_email(email_id: int) -> EmailOut | None:
    """One `emails` row, or None."""
    row = query_one(f"SELECT {_COLUMNS} FROM emails WHERE id = %s", (email_id,))
    return EmailOut(**row) if row else None


def list_emails(opportunity_id: int | None) -> list[EmailOut]:
    """Emails for one opportunity (or the triage list when None), effective-date DESC.

    Effective date = `COALESCE(occurred_at, created_at)`; ties break on `id DESC`.
    Consumed by `services.timeline.build_timeline`.
    """
    if opportunity_id is None:
        rows = query(
            f"""
            SELECT {_COLUMNS} FROM emails
            WHERE triage_status = 'unrouted'
            ORDER BY COALESCE(occurred_at, created_at) DESC, id DESC
            """
        )
    else:
        rows = query(
            f"""
            SELECT {_COLUMNS} FROM emails
            WHERE opportunity_id = %s
            ORDER BY COALESCE(occurred_at, created_at) DESC, id DESC
            """,
            (opportunity_id,),
        )
    return [EmailOut(**row) for row in rows]


def index(opportunity_id: int, limit: int) -> tuple[list[dict], int]:
    """One opportunity's mail as an index, newest first: no bodies.

    The `list_emails` agent tool (026 S4, planned as I5-3). Direction is read
    from Gmail's `SENT` label, the ledger's rule, so `sent` here and
    `last_outbound` there cannot disagree. Returns up to `limit` rows and the
    total, so the caller can say what it left out.
    """
    rows = query(
        """
        SELECT id, coalesce(occurred_at, created_at) AS effective_at,
               'SENT' = ANY(labels) AS sent, from_name, from_addr, to_addrs, subject,
               length(body) AS body_chars, count(*) OVER () AS total
        FROM emails
        WHERE opportunity_id = %(opp)s
        ORDER BY coalesce(occurred_at, created_at) DESC, id DESC
        LIMIT %(limit)s
        """,
        {"opp": opportunity_id, "limit": limit},
    )
    return rows, (rows[0]["total"] if rows else 0)


def is_sent(email_id: int) -> bool:
    """Whether the owner sent it — the same `SENT` label rule as `index`."""
    row = query_one("SELECT 'SENT' = ANY(labels) AS sent FROM emails WHERE id = %s", (email_id,))
    return bool(row and row["sent"])


def readable_text(email: EmailOut) -> str:
    """What an email says, as the agent reads it and as its evidence is checked:
    the subject, then the body — or Gmail's preview line when no body was
    fetched. One definition, so a quote copied from `get_email` always passes."""
    return "\n".join(part for part in (email.subject, email.body or email.snippet) if part)


def create_email(opportunity_id: int | None, payload: EmailCreate) -> EmailOut:
    """Insert a manually-logged email.

    `payload.notes` is Matt's annotation ABOUT the email, distinct from `body`
    (the email's own text).
    """
    placed = opportunity_id is not None
    row = execute(
        f"""
        INSERT INTO emails (
            opportunity_id, contact_id, from_addr, subject, body, notes,
            occurred_at, source, external_id, triage_status, match_method, triaged_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        RETURNING {_COLUMNS}
        """,
        (
            opportunity_id,
            payload.contact_id,
            payload.from_addr,
            payload.subject,
            payload.body,
            payload.notes,
            payload.occurred_at,
            payload.source,
            payload.external_id,
            TriageStatus.ASSIGNED if placed else TriageStatus.UNROUTED,
            MatchMethod.HUMAN if placed else None,
        ),
    )
    assert row is not None
    return EmailOut(**row)


def update_email(email_id: int, payload: EmailUpdate) -> EmailOut | None:
    """Partial update (`exclude_unset=True`). None if the id is unknown.

    Setting `opportunity_id` re-assigns the email; explicit null detaches it
    back to the triage list. Either way it is a person's placement, so the
    sync will not move it (except a detached one, which the rules may route).
    """
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        return get_email(email_id)
    if "opportunity_id" in fields:
        placed = fields["opportunity_id"] is not None
        fields["triage_status"] = TriageStatus.ASSIGNED if placed else TriageStatus.UNROUTED
        fields["match_method"] = MatchMethod.HUMAN if placed else None

    set_clause = ", ".join(f"{col} = %s" for col in fields)
    if "opportunity_id" in fields:
        set_clause += ", triaged_at = now()"
    params = (*fields.values(), email_id)
    row = execute(
        f"""
        UPDATE emails
        SET {set_clause}
        WHERE id = %s
        RETURNING {_COLUMNS}
        """,
        params,
    )
    return EmailOut(**row) if row else None


def delete_email(email_id: int) -> bool:
    """Delete an email. True if a row was removed."""
    row = execute("DELETE FROM emails WHERE id = %s RETURNING id", (email_id,))
    return row is not None


# ── triage (ingest I3) ────────────────────────────────────────────────────────


def assign_email(email_id: int, opportunity_id: int) -> tuple[EmailOut, int] | None:
    """A person attaches a message. Returns it and how many thread siblings
    moved with it; None if the id is unknown. Raises `Tombstoned` for a row
    with nothing left to place, and psycopg's ForeignKeyViolation for an
    unknown opportunity.

    The rest of the Gmail thread follows, EXCEPT messages a person placed
    (`assigned`) or erased: the rules own only `matched` and `unrouted`.
    """
    with transaction() as conn:
        row = conn.execute(
            "SELECT triage_status, thread_id FROM emails WHERE id = %s FOR UPDATE", (email_id,)
        ).fetchone()
        if row is None:
            return None
        if row["triage_status"] in (TriageStatus.PERSONAL, TriageStatus.FILTERED):
            raise Tombstoned(email_id)
        email = conn.execute(
            f"""
            UPDATE emails
            SET opportunity_id = %(opp)s, triage_status = 'assigned', match_method = 'human',
                triaged_at = now()
            WHERE id = %(id)s
            RETURNING {_COLUMNS}
            """,
            {"opp": opportunity_id, "id": email_id},
        ).fetchone()
        moved = 0
        if row["thread_id"]:
            moved = conn.execute(
                """
                UPDATE emails
                SET opportunity_id = %(opp)s, triage_status = 'matched',
                    match_method = 'thread', triaged_at = now()
                WHERE thread_id = %(thread)s AND id <> %(id)s
                  AND triage_status IN ('matched', 'unrouted')
                  AND opportunity_id IS DISTINCT FROM %(opp)s
                """,
                {"opp": opportunity_id, "thread": row["thread_id"], "id": email_id},
            ).rowcount
    return EmailOut(**email), moved


def mark_personal(email_id: int) -> EmailOut | None:
    """Not job mail. Erases the row to a tombstone; the sync skips its Gmail
    id for good. Not reversible: the content is gone, which is the point."""
    row = execute(
        f"""
        UPDATE emails SET triage_status = 'personal', {_ERASE}
        WHERE id = %(id)s
        RETURNING {_COLUMNS}
        """,
        {"id": email_id},
    )
    return EmailOut(**row) if row else None


def ignore_sender(address: str) -> int:
    """Never admit mail from `address` again (the sync tombstones it on
    arrival), and tombstone what is waiting in triage from it now. Mail from
    the sender already attached to an opportunity stays: a person or a rule
    decided that, and this is about what has not been decided."""
    address = address.strip().lower()
    with transaction() as conn:
        conn.execute(
            "INSERT INTO ignored_senders (address) VALUES (%s) ON CONFLICT DO NOTHING",
            (address,),
        )
        return conn.execute(
            f"""
            UPDATE emails SET triage_status = 'personal', {_ERASE}
            WHERE triage_status = 'unrouted' AND lower(from_addr) = %(a)s
            """,
            {"a": address},
        ).rowcount

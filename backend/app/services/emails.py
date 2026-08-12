"""Manually-logged emails.  OWNER: WP1.3.

FROZEN SIGNATURES (WP0.2) — fill the bodies, do not change names/args/returns.
This module must NOT import any sibling service module.

MVP is manual entry only (PRD §1 non-goals). The table already carries
`source` + `external_id` so the Gmail integration (PRD §10, Phase 3) drops in
behind the same functions.
"""

from app.db import execute, query, query_one
from app.models import EmailCreate, EmailOut, EmailUpdate

_COLUMNS = (
    "id, opportunity_id, contact_id, from_addr, subject, body, notes, "
    "occurred_at, source, external_id, created_at"
)


def get_email(email_id: int) -> EmailOut | None:
    """One `emails` row, or None."""
    row = query_one(f"SELECT {_COLUMNS} FROM emails WHERE id = %s", (email_id,))
    return EmailOut(**row) if row else None


def list_emails(opportunity_id: int | None) -> list[EmailOut]:
    """Emails for one opportunity (or unassigned when None), effective-date DESC.

    Effective date = `COALESCE(occurred_at, created_at)`; ties break on `id DESC`.
    Consumed by `services.timeline.build_timeline`.
    """
    if opportunity_id is None:
        rows = query(
            f"""
            SELECT {_COLUMNS} FROM emails
            WHERE opportunity_id IS NULL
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


def create_email(opportunity_id: int | None, payload: EmailCreate) -> EmailOut:
    """Insert a manually-logged email.

    `payload.notes` is Matt's annotation ABOUT the email, distinct from `body`
    (the email's own text).
    """
    row = execute(
        f"""
        INSERT INTO emails (
            opportunity_id, contact_id, from_addr, subject, body, notes,
            occurred_at, source, external_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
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
        ),
    )
    assert row is not None
    return EmailOut(**row)


def update_email(email_id: int, payload: EmailUpdate) -> EmailOut | None:
    """Partial update (`exclude_unset=True`). None if the id is unknown.

    Setting `opportunity_id` re-assigns the email; explicit null detaches it.
    """
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        return get_email(email_id)

    set_clause = ", ".join(f"{col} = %s" for col in fields)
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

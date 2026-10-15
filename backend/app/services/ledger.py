"""The pipeline ledger — one row per opportunity, with its contact dates.

Moved here from `chat._load_ledger` in Phase E Commit 1, unchanged, so that two
readers share one definition of ACTIVITY: corpus chat renders it into a prompt,
and the agent's `list_opportunities` tool filters on it. A second query would
have forked the definition of "quiet" that the Commit 3 sweep is built on.

Moving it is not an edit to `chat.build_context`, which Phase D needs frozen
(`phase_e_plan.md` §0); `tests/test_chat.py` pins that function's output
byte-for-byte against a golden file generated before the move.

Takes the scope as plain id tuples rather than a `ChatScope`, because `chat`
imports this module and the reverse edge would be a cycle.
"""

from collections.abc import Sequence
from datetime import date

from app.db import query, query_one


def load(opportunity_ids: Sequence[int] = (), note_ids: Sequence[int] = ()) -> list[dict]:
    """One row per pipeline opportunity in scope, with its contact dates.

    Empty on both = every pipeline opportunity. Otherwise the scoped
    opportunities PLUS the owners of any scoped notes — a union, as a chat
    scope means everywhere — so the ledger and the conversations never disagree
    about what is in view.

    LAST CONTACT IS NOTES AND EMAILS ONLY. A status change is the user's own
    bookkeeping, not the employer speaking — measured 2026-09-16, an
    interviewing role had a week-old status change and a conversation that day.
    A follow-up is owed on the employer's silence, so status changes are left
    out on purpose.
    """
    if not opportunity_ids and not note_ids:
        where = ""
        params: dict = {}
    else:
        where = """
          AND (o.id = ANY(%(opps)s)
               OR o.id IN (SELECT opportunity_id FROM notes WHERE id = ANY(%(notes)s)))
        """
        params = {"opps": list(opportunity_ids), "notes": list(note_ids)}

    return query(
        f"""
        WITH contact AS (
            SELECT opportunity_id, occurred_at FROM notes
            WHERE dismissed_at IS NULL AND opportunity_id IS NOT NULL
            UNION ALL
            SELECT opportunity_id, occurred_at FROM emails
            WHERE opportunity_id IS NOT NULL
        )
        SELECT o.id, co.name AS company, o.job_title, o.status, o.excitement,
               o.work_mode, o.salary, o.created_at,
               min(c.occurred_at) AS first_contact,
               max(c.occurred_at) AS last_contact,
               (SELECT count(*) FROM notes n
                WHERE n.opportunity_id = o.id AND n.dismissed_at IS NULL) AS note_count
        FROM opportunities o
        LEFT JOIN companies co ON co.id = o.company_id
        LEFT JOIN contact c ON c.opportunity_id = o.id
        WHERE o.kind = 'pipeline' {where}
        GROUP BY o.id, co.name
        ORDER BY o.id
        """,
        params,
    )


def today() -> date:
    """Today in the database session's timezone — the one its timestamps are
    returned in — so `days since` agrees with the dates printed beside it."""
    row = query_one("SELECT current_date AS today")
    assert row is not None
    return row["today"]

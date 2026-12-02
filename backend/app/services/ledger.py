"""The pipeline ledger — one row per opportunity, with its contact dates.

Moved here from `chat._load_ledger` in Phase E Commit 1, unchanged, so that two
readers share one definition of ACTIVITY: corpus chat renders it into a prompt,
and the agent's `list_opportunities` tool filters on it. A second query would
have forked the definition of "quiet" that the Commit 3 sweep is built on.

Moving it is not an edit to `chat.build_context`, which Phase D needs frozen
(`012_phase_e_plan.md` §0); `tests/test_chat.py` pins that function's output
byte-for-byte against a golden file generated before the move.

Takes the scope as plain id tuples rather than a `ChatScope`, because `chat`
imports this module and the reverse edge would be a cycle.
"""

from collections.abc import Sequence
from datetime import date

from app.db import query, query_one

#: The employer's side of the record: notes, and mail the owner did not send.
_LAST_INBOUND = "max(c.occurred_at) FILTER (WHERE c.inbound)"

#: Days since the employer last spoke — or since the row was created, if never.
#: The owner's own mail does not count: a follow-up sent yesterday leaves the
#: employer exactly as silent as before (`017_mail_direction_fix.md` P3).
#: `::date` casts in the session timezone, the same one `today()` and every
#: rendered date use.
_DAYS_QUIET = f"current_date - coalesce({_LAST_INBOUND}, o.created_at)::date"

_LAST_OUTBOUND = "max(c.occurred_at) FILTER (WHERE NOT c.inbound)"

#: Days since the owner last wrote; NULL if they never have. Rendered rather
#: than left for the model to subtract, for the reason `days_quiet` is.
_DAYS_SINCE_OUTBOUND = f"current_date - ({_LAST_OUTBOUND})::date"

#: Whose turn it is. `them`: the owner's mail is the newest contact, so the
#: employer owes the reply. `us`: the employer spoke last, or nobody has.
_BALL_IN_COURT = (
    f"CASE WHEN {_LAST_OUTBOUND} > coalesce({_LAST_INBOUND}, '-infinity') THEN 'them' ELSE 'us' END"
)

#: When the opportunity last moved INTO its current status — or when it was
#: created, if it never moved. Not part of `days_quiet`: a status change is the
#: owner's bookkeeping, not the employer speaking. It is the clock for rules
#: about a stage, so a role bookmarked months ago and applied to yesterday is
#: one day into `applied`, not months (026, decision 1).
_ENTERED_STATUS_AT = """coalesce(
    (SELECT max(s.changed_at) FROM status_changes s
     WHERE s.opportunity_id = o.id AND s.to_status = o.status),
    o.created_at)"""


def load(
    opportunity_ids: Sequence[int] = (),
    note_ids: Sequence[int] = (),
    *,
    statuses: Sequence[str] | None = None,
    min_days_quiet: int | None = None,
    has_contact: bool | None = None,
    company: str | None = None,
    ball_in_court: str | None = None,
) -> list[dict]:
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

    DIRECTION. Mail carrying Gmail's `SENT` label is OUTBOUND, the owner
    speaking; every other contact is INBOUND. Notes count as inbound: a meeting
    is the employer in the room. A hand-entered email has no labels and counts
    as inbound, which is what it did before direction existed. Each row has
    `last_inbound` and `last_outbound`, plus `last_contact` / `first_contact`
    over both, which chat's ledger table renders unchanged (its golden file is
    pinned, and Phase D needs `build_context` frozen).

    DAYS QUIET counts from the last INBOUND contact, or from `created_at` when
    there has been none — so a bookmark nobody ever answered still ages, rather
    than being either "never quiet" or infinitely stale, and five unanswered
    nudges do not make a role look active. It is computed in SQL so the
    `min_days_quiet` filter and the reported number cannot disagree.
    `has_contact` is either direction.

    BALL IN COURT is `them` when the owner's mail is newer than anything the
    employer said, else `us`. In SQL for the same reason as days quiet: the
    `ball_in_court` filter and the reported value are one expression.
    DAYS SINCE OUTBOUND is how long the owner has waited on a reply, the
    number a follow-up should be judged by when the ball is in their court.

    ENTERED STATUS AT is the newest status change into the current status, or
    `created_at` if there is none — the clock for a rule about a stage (026).

    The keyword filters exist for the agent's `list_opportunities` tool and are
    evaluated by the database, not by a model scanning rows. Chat passes none of
    them, and its output is pinned byte-identical (`tests/test_chat.py`).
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

    if statuses is not None:
        where += " AND o.status = ANY(%(statuses)s)"
        params["statuses"] = list(statuses)

    if company is not None:
        # Substring, case-insensitive: the model has a name from the user's
        # sentence ("prep me for Acme"), not the stored spelling. LIKE's own
        # wildcards are escaped so a name with `%` or `_` matches literally.
        escaped = company.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where += " AND co.name ILIKE %(company)s"
        params["company"] = f"%{escaped}%"

    having = []
    if min_days_quiet is not None:
        having.append(f"{_DAYS_QUIET} >= %(min_days_quiet)s")
        params["min_days_quiet"] = min_days_quiet
    if has_contact is not None:
        having.append("max(c.occurred_at) IS " + ("NOT NULL" if has_contact else "NULL"))
    if ball_in_court is not None:
        having.append(f"{_BALL_IN_COURT} = %(ball_in_court)s")
        params["ball_in_court"] = ball_in_court
    having_sql = f"HAVING {' AND '.join(having)}" if having else ""

    return query(
        f"""
        WITH contact AS (
            SELECT opportunity_id, occurred_at, true AS inbound FROM notes
            WHERE dismissed_at IS NULL AND opportunity_id IS NOT NULL
            UNION ALL
            SELECT opportunity_id, occurred_at, NOT ('SENT' = ANY(labels)) FROM emails
            WHERE opportunity_id IS NOT NULL
        )
        SELECT o.id, co.name AS company, o.job_title, o.status, o.excitement,
               o.work_mode, o.salary, o.created_at,
               min(c.occurred_at) AS first_contact,
               max(c.occurred_at) AS last_contact,
               {_LAST_INBOUND} AS last_inbound,
               {_LAST_OUTBOUND} AS last_outbound,
               {_DAYS_SINCE_OUTBOUND} AS days_since_outbound,
               {_BALL_IN_COURT} AS ball_in_court,
               {_DAYS_QUIET} AS days_quiet,
               {_ENTERED_STATUS_AT} AS entered_status_at,
               (SELECT count(*) FROM notes n
                WHERE n.opportunity_id = o.id AND n.dismissed_at IS NULL) AS note_count
        FROM opportunities o
        LEFT JOIN companies co ON co.id = o.company_id
        LEFT JOIN contact c ON c.opportunity_id = o.id
        WHERE o.kind = 'pipeline' {where}
        GROUP BY o.id, co.name
        {having_sql}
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

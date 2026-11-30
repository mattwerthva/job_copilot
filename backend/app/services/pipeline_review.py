"""Everything the agent needs to know about a set of opportunities, in three
queries — the data behind the `review_pipeline` tool (026 S2).

Why it exists: measured on agent run 9, a status brief over eight
`interviewing` roles spent six of its ten model calls descending two rungs per
opportunity — `get_opportunity` for the note index, then `get_note` for the
newest summary — before it knew where any of them stood. This returns the
ledger's facts plus the newest summaries for every opportunity at once.

Three queries rather than one per opportunity: newest notes (a window
function), linked contacts, pending suggestions. Each is keyed by
opportunity id and returned as a dict, so the tool composes them with the
ledger rows without asking the database again.

Reads `ai_summary` only — never a body or transcript. Those stay on the
detail rung (`get_note`), where the model asks for them by id.
"""

from collections import defaultdict
from collections.abc import Sequence

from app.db import query


def newest_notes(opportunity_ids: Sequence[int], per_opportunity: int) -> dict[int, list[dict]]:
    """Up to `per_opportunity` newest notes for each opportunity, newest first,
    with their summary — the order `notes.list_notes` uses (effective date
    DESC, then id DESC), so "newest" means the same thing on both rungs.

    Also returns each opportunity's live note count as `total` on every row,
    so the caller can say how many it left out.
    """
    if not opportunity_ids or per_opportunity <= 0:
        return {}
    rows = query(
        """
        SELECT * FROM (
            SELECT n.id, n.opportunity_id, n.kind, n.title, n.ai_summary,
                   coalesce(n.occurred_at, n.created_at) AS effective_at,
                   row_number() OVER w AS rank,
                   count(*) OVER (PARTITION BY n.opportunity_id) AS total
            FROM notes n
            WHERE n.opportunity_id = ANY(%(ids)s) AND n.dismissed_at IS NULL
            WINDOW w AS (PARTITION BY n.opportunity_id
                         ORDER BY coalesce(n.occurred_at, n.created_at) DESC, n.id DESC)
        ) ranked
        WHERE rank <= %(per)s
        ORDER BY opportunity_id, rank
        """,
        {"ids": list(opportunity_ids), "per": per_opportunity},
    )
    out: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        out[row["opportunity_id"]].append(row)
    return dict(out)


def contacts(opportunity_ids: Sequence[int]) -> dict[int, list[dict]]:
    """Linked contacts per opportunity, `id ASC` (as `list_contacts`), with
    whether each is the primary one."""
    if not opportunity_ids:
        return {}
    rows = query(
        """
        SELECT oc.opportunity_id, c.id, c.name, c.title,
               c.id = o.primary_contact_id AS is_primary
        FROM opportunity_contacts oc
        JOIN contacts c ON c.id = oc.contact_id
        JOIN opportunities o ON o.id = oc.opportunity_id
        WHERE oc.opportunity_id = ANY(%(ids)s)
        ORDER BY oc.opportunity_id, c.id
        """,
        {"ids": list(opportunity_ids)},
    )
    out: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        out[row["opportunity_id"]].append(row)
    return dict(out)


def pending_suggestions(opportunity_ids: Sequence[int]) -> dict[int, list[dict]]:
    """Suggestions waiting on a person, per opportunity, oldest first — so the
    model sees what is already filed instead of filing it again and reading
    `already_pending` back."""
    if not opportunity_ids:
        return {}
    rows = query(
        """
        SELECT id, opportunity_id, kind, title, payload
        FROM agent_suggestions
        WHERE opportunity_id = ANY(%(ids)s) AND status = 'pending'
        ORDER BY opportunity_id, created_at, id
        """,
        {"ids": list(opportunity_ids)},
    )
    out: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        out[row["opportunity_id"]].append(row)
    return dict(out)

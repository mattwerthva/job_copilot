"""Agent suggestions — work items the agent files and a human decides.

The agent-side twin of `field_proposals`. A proposal is a VALUE for a column;
a suggestion is an ACTION: follow up with someone, change a status, prepare for
something. Same shape of gate: the agent files a pending row, a person marks it
done or dismisses it, and only a status change writes anything — through
`opportunities.update_opportunity`, the function the form calls.

So the agent cannot change pipeline state. Not because it is told not to:
`suggest_action` is the only door it has here, and this module only ever
INSERTs into `agent_suggestions`.

── the rules that keep the list worth reading ───────────────────────────────
A scheduled sweep (Commit 3) will run every night. Without these, the same
follow-up lands every morning and the list stops being read:

  * ALREADY_PENDING   — one pending row per (opportunity, dedup_key), backed by
                        a partial unique index so a race cannot double-file.
  * RESOLVED_RECENTLY — a done or dismissed suggestion holds until something
                        new happens on the opportunity: a note, an email or a
                        status change dated after the decision. "Follow up"
                        dismissed today may be right again after the next call.
                        A FOLLOW-UP re-arms only on the employer's side — a
                        note or mail the owner did not send. Marking "follow up
                        with Sam" done and then sending it must not make the
                        sent message itself the news that re-files it
                        (`017_mail_direction_fix.md` P3b).
  * MATCHES_CURRENT   — a status change to the status it already has.

And two that are errors, not skips, because the agent got something wrong and
should be told so it can correct it in the same run:

  * every evidence quote must appear verbatim in its note or email, and that
    note or email must belong to this opportunity — the extraction check
    (`extract.normalise`), applied to a suggestion;
  * no status change on an opportunity a person has closed. A terminal status
    is a human decision, and the agent does not reopen it.
"""

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.db import query, query_one, transaction
from app.enums import (
    Status,
    SuggestionKind,
    SuggestionSkipReason,
    SuggestionStatus,
    is_terminal,
)
from app.models import OpportunityUpdate, SuggestionEvidence, SuggestionOut
from app.services import emails as emails_service
from app.services import extract
from app.services import opportunities as opportunities_service


class SuggestionInvalid(ValueError):
    """The agent filed something that cannot be a suggestion as stated. The
    message is written for the model to read and correct."""


class SuggestionNotPending(RuntimeError):
    """Done or dismiss on a suggestion that was already decided."""


class SuggestionTargetMissing(RuntimeError):
    """The opportunity an accepted status change would write to is gone."""


def dedup_key(kind: SuggestionKind, to_status: Status | None) -> str:
    """What counts as "the same suggestion" — see `SuggestionKind`."""
    if kind is SuggestionKind.STATUS_CHANGE:
        return f"{kind.value}:{to_status.value if to_status else ''}"
    return kind.value


def _check_evidence(opportunity_id: int, evidence: list[SuggestionEvidence]) -> None:
    for item in evidence:
        if item.email_id is not None:
            _check_email_evidence(opportunity_id, item.email_id, item.quote)
            continue
        note = query_one(
            "SELECT id, opportunity_id, title, ai_summary, body, transcript "
            "FROM notes WHERE id = %(id)s",
            {"id": item.note_id},
        )
        if note is None or note["opportunity_id"] != opportunity_id:
            raise SuggestionInvalid(
                f"note {item.note_id} is not attached to opportunity {opportunity_id}; "
                "cite notes from this opportunity's get_opportunity index"
            )
        quote = item.quote.strip()
        if not quote or extract.normalise(quote) not in extract.normalise(
            extract.build_source_text(note)
        ):
            raise SuggestionInvalid(
                f"the quote is not in note {item.note_id}; copy a span verbatim "
                "from get_note, or leave evidence empty if the reason is not a quote"
            )


def _check_email_evidence(opportunity_id: int, email_id: int, quote: str) -> None:
    """The note rule, for mail (026 S4): the email belongs to this opportunity
    and the quote is in its subject or body, as `get_email` showed them."""
    email = emails_service.get_email(email_id)
    if email is None or email.opportunity_id != opportunity_id:
        raise SuggestionInvalid(
            f"email {email_id} is not attached to opportunity {opportunity_id}; "
            "cite emails from this opportunity's list_emails index"
        )
    quote = quote.strip()
    if not quote or extract.normalise(quote) not in extract.normalise(
        emails_service.readable_text(email)
    ):
        raise SuggestionInvalid(
            f"the quote is not in email {email_id}; copy a span verbatim from "
            "get_email, or leave evidence empty if the reason is not a quote"
        )


#: The newest moment anything happened on the opportunity. A note counts from
#: when it entered the tracker or when it took place, whichever is later — a
#: future-dated meeting is news when it is scheduled. `updated_at` is
#: deliberately not used: it moves on every embedding and extraction stamp.
#: `greatest` ignores NULLs, so a dropped term below is simply absent.
def _last_activity(inbound_only: bool) -> str:
    """With `inbound_only`, the employer's side alone: notes, and mail without
    Gmail's SENT label. The owner's sent mail and status changes (the owner's
    bookkeeping) are left out — the ledger's definition of quiet."""
    sent = "AND NOT ('SENT' = ANY(labels))" if inbound_only else ""
    status = (
        "NULL"
        if inbound_only
        else "(SELECT max(changed_at) FROM status_changes WHERE opportunity_id = %(opp)s)"
    )
    return f"""
    SELECT greatest(
        (SELECT max(greatest(created_at, coalesce(occurred_at, created_at)))
           FROM notes WHERE opportunity_id = %(opp)s AND dismissed_at IS NULL),
        (SELECT max(greatest(created_at, coalesce(occurred_at, created_at)))
           FROM emails WHERE opportunity_id = %(opp)s {sent}),
        {status}
    ) AS at
"""


def _resolved_since_last_activity(opportunity_id: int, kind: SuggestionKind, key: str) -> bool:
    activity = _last_activity(inbound_only=kind is SuggestionKind.FOLLOW_UP)
    row = query_one(
        f"""
        SELECT 1 FROM agent_suggestions s
        WHERE s.opportunity_id = %(opp)s AND s.dedup_key = %(key)s
          AND s.status <> 'pending'
          AND s.resolved_at >= coalesce(({activity}), '-infinity'::timestamptz)
        LIMIT 1
        """,
        {"opp": opportunity_id, "key": key},
    )
    return row is not None


def suggest(
    opportunity_id: int,
    kind: SuggestionKind,
    title: str,
    rationale: str,
    evidence: list[SuggestionEvidence],
    to_status: Status | None = None,
    *,
    agent_run_id: int | None = None,
) -> dict:
    """File one suggestion, or say why not. Returns what the model reads:
    `{"outcome": "filed", "suggestion_id": n}` or
    `{"outcome": "skipped", "reason": ...}`. Raises `SuggestionInvalid` when
    the input is wrong rather than merely redundant."""
    opportunity = opportunities_service.get_opportunity(opportunity_id)
    if opportunity is None:
        raise SuggestionInvalid(f"there is no opportunity {opportunity_id}")

    if kind is SuggestionKind.STATUS_CHANGE:
        if to_status is None:
            raise SuggestionInvalid("a status_change suggestion needs to_status")
        if is_terminal(opportunity.status):
            raise SuggestionInvalid(
                f"opportunity {opportunity_id} is {opportunity.status}, a closed status a "
                "person set; the agent does not reopen or re-close it"
            )
        if to_status == opportunity.status:
            return {"outcome": "skipped", "reason": SuggestionSkipReason.MATCHES_CURRENT}
    elif to_status is not None:
        raise SuggestionInvalid(f"to_status only applies to status_change, not {kind.value}")

    _check_evidence(opportunity_id, evidence)

    key = dedup_key(kind, to_status)
    if _resolved_since_last_activity(opportunity_id, kind, key):
        return {"outcome": "skipped", "reason": SuggestionSkipReason.RESOLVED_RECENTLY}

    try:
        with transaction() as conn:
            row = conn.execute(
                """
                INSERT INTO agent_suggestions
                    (opportunity_id, agent_run_id, kind, dedup_key, title, rationale,
                     evidence, payload)
                VALUES (%(opp)s, %(run)s, %(kind)s, %(key)s, %(title)s, %(rationale)s,
                        %(evidence)s, %(payload)s)
                RETURNING id
                """,
                {
                    "opp": opportunity_id,
                    "run": agent_run_id,
                    "kind": kind.value,
                    "key": key,
                    "title": title,
                    "rationale": rationale,
                    "evidence": Jsonb([e.model_dump(exclude_none=True) for e in evidence]),
                    "payload": Jsonb({"to_status": to_status.value} if to_status else {}),
                },
            ).fetchone()
    except UniqueViolation:
        # The partial unique index: one pending row per (opportunity, key).
        return {"outcome": "skipped", "reason": SuggestionSkipReason.ALREADY_PENDING}
    return {"outcome": "filed", "suggestion_id": row["id"]}


# ── reading and deciding ─────────────────────────────────────────────────────

_SELECT = """
    SELECT s.*, co.name AS company, o.job_title, o.status AS opportunity_status
    FROM agent_suggestions s
    JOIN opportunities o ON o.id = s.opportunity_id
    LEFT JOIN companies co ON co.id = o.company_id
"""


def list_suggestions(
    opportunity_id: int | None = None, include_resolved: bool = False
) -> list[SuggestionOut]:
    """Pending suggestions, oldest first — one opportunity's, or the whole
    pipeline's. `include_resolved` adds done and dismissed rows, which ARE the
    memory: "why did it stop suggesting X?" is answered by reading them."""
    rows = query(
        _SELECT
        + """
        WHERE (%(opp)s::int IS NULL OR s.opportunity_id = %(opp)s)
          AND (%(all)s OR s.status = 'pending')
        ORDER BY s.created_at ASC, s.id ASC
        """,
        {"opp": opportunity_id, "all": include_resolved},
    )
    return [SuggestionOut(**row) for row in rows]


def get_suggestion(suggestion_id: int) -> SuggestionOut | None:
    row = query_one(_SELECT + " WHERE s.id = %(id)s", {"id": suggestion_id})
    return SuggestionOut(**row) if row else None


def accept(suggestion_id: int) -> SuggestionOut | None:
    """Mark it done — and for a status change, write the status first.

    Write, then mark: the same order and reason as `proposals.accept`. A crash
    between the two leaves the status written and the suggestion pending, which
    a second click resolves harmlessly. The other order could record `done` for
    a write that never happened.
    """
    row = query_one("SELECT * FROM agent_suggestions WHERE id = %(id)s", {"id": suggestion_id})
    if row is None:
        return None
    if row["status"] != SuggestionStatus.PENDING.value:
        raise SuggestionNotPending(f"suggestion {suggestion_id} is already {row['status']}")

    if row["kind"] == SuggestionKind.STATUS_CHANGE.value:
        update = OpportunityUpdate(status=Status(row["payload"]["to_status"]))
        if opportunities_service.update_opportunity(row["opportunity_id"], update) is None:
            raise SuggestionTargetMissing(
                f"suggestion {suggestion_id} targets opportunity {row['opportunity_id']}, "
                "which no longer exists"
            )
    return _resolve(suggestion_id, SuggestionStatus.DONE)


def dismiss(suggestion_id: int) -> SuggestionOut | None:
    """Refuse it. Writes nothing but this row, and this row is the memory."""
    row = query_one("SELECT status FROM agent_suggestions WHERE id = %(id)s", {"id": suggestion_id})
    if row is None:
        return None
    if row["status"] != SuggestionStatus.PENDING.value:
        raise SuggestionNotPending(f"suggestion {suggestion_id} is already {row['status']}")
    return _resolve(suggestion_id, SuggestionStatus.DISMISSED)


def _resolve(suggestion_id: int, status: SuggestionStatus) -> SuggestionOut | None:
    with transaction() as conn:
        conn.execute(
            """
            UPDATE agent_suggestions SET status = %(status)s, resolved_at = now()
            WHERE id = %(id)s AND status = 'pending'
            """,
            {"id": suggestion_id, "status": status.value},
        )
    return get_suggestion(suggestion_id)

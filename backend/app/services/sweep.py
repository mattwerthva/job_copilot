"""The pipeline sweep — an agent run nobody asked for (026 S5).

Two halves, and the line between them is the point:

  * WHICH opportunities to look at is a WORKFLOW. A rule over the ledger's
    facts nominates them (`nominate`), and a query drops the ones already
    looked at (`_already_seen`). Whether a role is quiet does not depend on
    reading anything, so no model call is spent deciding it.
  * WHAT, if anything, to file is the AGENT's: it reads the nominated roles in
    one `review_pipeline` call and files suggestions through the same gate an
    interactive run uses. Being nominated is not a finding — right after an
    interview the ball reads `us` while the employer owes the feedback.

The rules, per stage (decision 1):

    interviewing, screening   ball them: days_since_outbound >= active_days
                              ball us:   days_quiet          >= active_days
    applied                   days since max(last inbound, entered applied)
                              >= applied_days
    bookmark                  any note or mail — evidence of a later stage
                              may be in it; there is no quiet rule
    anything else             never (terminal statuses are a person's)

Bounded: at most `sweep_max_opportunities` per run, the most active stages
first. The rest wait — and so that they are not starved by the same
top-of-list roles every night, a role this sweep has examined is not
nominated again until something new happens on it or `sweep_active_days`
pass. A role with a suggestion already pending is not nominated either: it is
waiting on a person, not on the agent.

Refuses to start when mail is stale (decision 2): a reply that has not been
synced reads as silence, and the sweep would file a confident, wrong
follow-up. A refusal is a recorded run (`not_run`), not a silent skip.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime

from app.config import Settings, get_settings
from app.db import query, query_one
from app.enums import AgentRunStatus, Status, TaskKind
from app.models import SweepStatus, Task
from app.services import agent, gmail_sync, ledger, tasks

#: What the sweep may call. The batch read, the rungs below it for a role whose
#: summary does not settle it (notes, and mail for a bookmark's evidence), and
#: the one write tool it needs. Left out: `search_notes` (19s per call in two
#: of two measured runs, and the candidates are already named),
#: `list_opportunities` (code chose the set), `get_jd` / `get_profile` (nothing
#: here is about fit), and `propose_field_change` (the sweep files actions).
SWEEP_TOOLS: tuple[str, ...] = (
    "review_pipeline",
    "get_opportunity",
    "get_note",
    "list_emails",
    "get_email",
    "suggest_action",
)

#: Review order when there are more candidates than the bound: the stages
#: where a missed follow-up costs most come first.
STAGE_ORDER: tuple[Status, ...] = (
    Status.INTERVIEWING,
    Status.SCREENING,
    Status.BOOKMARK,
    Status.APPLIED,
)

#: The run's prompt in history when it never got as far as choosing roles.
LABEL = "Pipeline sweep"


class SweepFailed(RuntimeError):
    """The run ended in `error`. Raised so the task records a failure."""


# ── which opportunities (the workflow half) ───────────────────────────────────


def nominate(row: dict, today: date, settings: Settings) -> tuple[int, str] | None:
    """Why this ledger row is worth a look, or None.

    Returns `(days, reason)`: `days` orders candidates within a stage (longest
    waiting first), `reason` is the line the model reads.
    """
    status = Status(row["status"])
    if status in (Status.INTERVIEWING, Status.SCREENING):
        if row["ball_in_court"] == "them":
            days = row["days_since_outbound"]
            if days >= settings.sweep_active_days:
                return days, f"you wrote last, {days} days ago; nothing from them since"
        else:
            days = row["days_quiet"]
            if days >= settings.sweep_active_days:
                return days, (
                    f"{days} days since anything from them (a meeting counts as theirs, "
                    "so they may owe feedback rather than you a reply)"
                )
        return None
    if status is Status.APPLIED:
        # Not `days_quiet`: that counts from creation when nothing inbound
        # exists, so a role bookmarked months ago and applied to yesterday
        # would read months quiet (decision 1).
        clock = row["entered_status_at"]
        if row["last_inbound"] is not None:
            clock = max(clock, row["last_inbound"])
        days = (today - clock.date()).days
        if days >= settings.sweep_applied_days:
            return days, f"{days} days in applied with nothing from them"
        return None
    if status is Status.BOOKMARK:
        if row["last_contact"] is not None:
            return 0, "has notes or mail; check them for an application or a call"
        return None
    return None


#: Nominated again only after something new happens on it: a note, an email
#: in either direction, or a status change — the owner's own moves included,
#: since sending an application is exactly what makes a bookmark worth
#: re-reading. Measured from the sweep task's creation, before it read
#: anything, so activity during a run is read again rather than missed.
_ALREADY_SEEN = """
    SELECT o.id FROM opportunities o
    WHERE o.id = ANY(%(ids)s)
      AND (
        EXISTS (SELECT 1 FROM agent_suggestions s
                WHERE s.opportunity_id = o.id AND s.status = 'pending')
        OR EXISTS (
          SELECT 1 FROM tasks t
          CROSS JOIN jsonb_array_elements_text(t.payload -> 'opportunity_ids') AS seen(id)
          WHERE t.kind = %(kind)s AND t.status = 'done'
            AND seen.id::bigint = o.id
            AND t.created_at >= now() - make_interval(days => %(recheck)s)
            AND t.created_at >= coalesce(greatest(
              (SELECT max(greatest(n.created_at, coalesce(n.occurred_at, n.created_at)))
                 FROM notes n WHERE n.opportunity_id = o.id AND n.dismissed_at IS NULL),
              (SELECT max(greatest(e.created_at, coalesce(e.occurred_at, e.created_at)))
                 FROM emails e WHERE e.opportunity_id = o.id),
              (SELECT max(sc.changed_at) FROM status_changes sc WHERE sc.opportunity_id = o.id)
            ), '-infinity'::timestamptz)
        )
      )
"""


def _already_seen(ids: Sequence[int], settings: Settings) -> set[int]:
    if not ids:
        return set()
    rows = query(
        _ALREADY_SEEN,
        {"ids": list(ids), "kind": "agent_sweep", "recheck": settings.sweep_active_days},
    )
    return {row["id"] for row in rows}


def candidates(settings: Settings | None = None) -> list[dict]:
    """Every opportunity due a look, in review order, unbounded. Each is the
    ledger row plus `reason` and `days`."""
    settings = settings or get_settings()
    today = ledger.today()
    rows = ledger.load(statuses=[s.value for s in STAGE_ORDER])
    picked = []
    for row in rows:
        why = nominate(row, today, settings)
        if why is not None:
            picked.append({**row, "days": why[0], "reason": why[1]})
    seen = _already_seen([row["id"] for row in picked], settings)
    order = {s.value: i for i, s in enumerate(STAGE_ORDER)}
    return sorted(
        (row for row in picked if row["id"] not in seen),
        key=lambda row: (order[row["status"]], -row["days"], row["id"]),
    )


# ── what to file (the agent half) ─────────────────────────────────────────────


def build_prompt(picked: Sequence[dict], today: date) -> str:
    ids = ", ".join(str(row["id"]) for row in picked)
    lines = "\n".join(
        f"- {row['id']} · {row['company'] or '(no company)'} — {row['job_title'] or '(no title)'}"
        f" · {row['status']} · {row['reason']}"
        for row in picked
    )
    return f"""\
This is the scheduled pipeline sweep. Nobody is watching this run: anything \
you file waits on /agent for the person to accept or dismiss, and your final \
answer is the record of what you decided.

Code has already chosen what to look at, by rule: the {len(picked)} \
opportunities below, each with the reason it was picked. Being picked is not \
a finding. Read first, and file nothing where nothing is owed.

1. Call review_pipeline once, with opportunity_ids [{ids}].
2. Decide each one from its newest summaries and dates:
   - interviewing or screening: suggest a follow_up when a nudge or a reply \
is owed. Not when the latest note sets a date that has not passed yet, or \
says the next move is theirs and it has been under a week.
   - applied: suggest a status_change to no_response when nothing has come \
back. Suggest a follow_up as well only if the role has a contact to write to.
   - bookmark: suggest a status_change to a later stage only on evidence in \
its mail or notes (list_emails, then get_email), under suggest_action's rule \
for what counts. No evidence, nothing filed.
   Read deeper (get_note, list_emails, get_email) only where a summary does \
not settle it, and do not re-file a suggestion already pending.
3. Quote the note or email that states the reason, as evidence, when one does.

Finish with one line per opportunity: what you filed, or why nothing.

Opportunities (as of {today.isoformat()}):
{lines}
"""


def _mail_age(last_success_at: datetime | None) -> str:
    if last_success_at is None:
        return "mail has never synced"
    hours = (datetime.now(UTC) - last_success_at).total_seconds() / 3600
    return f"mail is stale: last synced {hours:.1f} h ago"


def run(task: Task | None = None, *, settings: Settings | None = None, http_client=None) -> int:
    """One sweep, start to finish. Returns the agent run's id.

    Every exit is a recorded run: stale mail and an empty candidate list end
    as `not_run` with the reason, before any model call. An `error` run raises
    `SweepFailed`, so the task fails rather than reading `done`.
    """
    settings = settings or get_settings()
    task_id = task.id if task else None

    mail = gmail_sync.status(settings)
    if mail.stale:
        return agent.record_not_run(
            LABEL, SWEEP_TOOLS, _mail_age(mail.last_success_at), task_id=task_id
        )

    picked = candidates(settings)[: settings.sweep_max_opportunities]
    if not picked:
        return agent.record_not_run(
            LABEL, SWEEP_TOOLS, "no opportunity is due a review", task_id=task_id
        )
    if task is not None:
        # What this run examined, for the next run's `_already_seen`. Counts
        # only once the task is `done`, so a failed run re-examines them.
        tasks.set_payload(task, {"opportunity_ids": [row["id"] for row in picked]})

    prompt = build_prompt(picked, ledger.today())
    last = None
    for event in agent.run(prompt, allowlist=SWEEP_TOOLS, task_id=task_id, http_client=http_client):
        last = event
    match last:
        case agent.Done(status=AgentRunStatus.ERROR, run_id=run_id, error=error):
            raise SweepFailed(f"run {run_id}: {error}")
        case agent.Done(run_id=run_id):
            return run_id
        case agent.Failed(run_id=run_id, message=message):
            raise SweepFailed(f"run {run_id}: {message}")
    raise SweepFailed("the run ended without a terminal event")


# ── the trigger (026 S6) ──────────────────────────────────────────────────────
#
# A button and a `cron` line both land here, and both only ENQUEUE: the worker
# runs the sweep under its lease, fencing and spend ceiling, exactly as it
# would with nobody watching. Nothing runs in the request.


def held_for_mail(settings: Settings | None = None) -> bool:
    """Should the worker hold a queued sweep rather than start it now?

    True while Gmail is connected and a sync is OWED or LIVE (pending,
    running). The case is waking a laptop: the worker would claim the owed
    sync and the sweep in one pass, and the sweep would find mail stale and
    refuse (decision 2) with a sync seconds from finishing. Held, it starts
    on the first pass after the sync, with fresh mail.

    "Owed" as well as "live" because the sync task may not exist yet: the
    worker derives at most once per poll interval, on a monotonic clock, and
    on macOS that clock does not advance during sleep — so the first pass
    after waking can claim before it derives.

    This never hides a refusal. A sync that keeps failing leaves gaps where
    no sync is live and the next is not yet due; the sweep starts in one,
    finds mail stale, and records `not_run` with the age. Not connected → no
    sync will ever run, so nothing is held.
    """
    settings = settings or get_settings()
    if not gmail_sync.is_connected(settings):
        return False
    row = query_one(
        f"""
        SELECT ({gmail_sync.SYNC_OWED}) OR EXISTS (
          SELECT 1 FROM tasks
          WHERE kind = %(kind)s AND status IN ('pending', 'running')
        ) AS held
        """,
        {"interval": settings.gmail_sync_interval_seconds, "kind": TaskKind.SYNC_GMAIL.value},
    )
    return bool(row and row["held"])


class SweepLimitReached(RuntimeError):
    """Today's `sweep_daily_limit` is spent. Refused at the door rather than
    queued, because a queued task would sit until midnight and then run
    unannounced — a sweep nobody asked for at the hour they asked for it."""


def status(settings: Settings | None = None) -> SweepStatus:
    """The newest sweep task, its run if one started, and today's budget."""
    settings = settings or get_settings()
    row = query_one(
        """
        SELECT t.id, t.status, t.last_error, t.created_at, t.updated_at,
               (SELECT max(r.id) FROM agent_runs r WHERE r.task_id = t.id) AS run_id
        FROM tasks t
        WHERE t.kind = %(kind)s
        ORDER BY t.id DESC
        LIMIT 1
        """,
        {"kind": TaskKind.AGENT_SWEEP.value},
    )
    budget = {
        "started_today": tasks.started_today(TaskKind.AGENT_SWEEP),
        "daily_limit": settings.sweep_daily_limit,
    }
    if row is None:
        return SweepStatus(**budget)
    return SweepStatus(
        task_id=row["id"],
        task_status=row["status"],
        task_error=row["last_error"],
        requested_at=row["created_at"],
        updated_at=row["updated_at"],
        run_id=row["run_id"],
        **budget,
    )


def request(settings: Settings | None = None) -> SweepStatus:
    """Ask the worker for one sweep. Idempotent while one is waiting or
    running: the live-task index makes a second request a no-op, not a second
    run. Raises `SweepLimitReached` when today's budget is spent."""
    settings = settings or get_settings()
    current = status(settings)
    live = current.task_status in ("pending", "running")
    if not live and current.started_today >= settings.sweep_daily_limit:
        raise SweepLimitReached(
            f"{current.started_today} of {settings.sweep_daily_limit} sweeps already "
            "run today (sweep_daily_limit)"
        )
    if not live:
        # One attempt, matching the handler: a retry re-pays the whole run.
        tasks.enqueue(TaskKind.AGENT_SWEEP, max_attempts=1)
    return status(settings)

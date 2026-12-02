"""The task worker.

    uv run python -m app.worker            # run until Ctrl-C (make dev runs this)
    uv run python -m app.worker --once     # derive, drain what is due, exit
    uv run python -m app.worker --status   # task counts by kind and status

Design: `requirements/013_processing_pipeline.md` §7. The shared mechanics —
deriving, claiming, leases, fencing — are `services/tasks.py`. This module is
the POLICY per kind (`HANDLERS`) and the loop that applies it.

── the loop claims; the pool runs ───────────────────────────────────────────
One thread claims tasks and hands them to a thread pool; it never runs a task
itself. As soon as a slot frees it claims again, and it sleeps only when there
is nothing to claim — so under a backlog it never idles, and idle it costs one
cheap query per poll interval. Run N of these processes and `SKIP LOCKED`
splits the backlog between them with no coordination.

Threads, not `asyncio`: the stack beneath a task (psycopg, the Anthropic and
Voyage clients) is synchronous, the work is I/O-bound so the GIL is released
while it waits, and `db.get_conn()` opens a connection per call, so threads
share nothing.

── stopping is abrupt, on purpose ───────────────────────────────────────────
Ctrl-C exits immediately rather than waiting for in-flight tasks (a synchronous
extraction can take a minute). Safe because of the lease: an abandoned task is
`running` with a deadline, and the next worker takes it back once that passes.
An interrupted `replace_chunks` is one transaction and rolls back. Stopping
cleanly would just be a slower way of reaching the same state.

── an outage is a pause, not an exit ────────────────────────────────────────
Two failure scopes. A task's own exception is caught in `_run_one` and retried
through `attempts`. The loop's bookkeeping — `derive` and `fill` — also talks
to Postgres, and an error THERE belongs to no task: a database restart refuses
the next poll. `run_forever` catches it per turn, logs it, backs off (doubling
from the poll interval, capped at `MAX_BACKOFF_SECONDS`) and tries again; the
first good turn resets the delay. `--once` (`drain`) stays fail-fast: it is run
by hand, and a non-zero exit is the right answer there.
(`requirements/017_mail_direction_fix.md` P1 — an unguarded `derive` once ended the
process on a container recreate, and sync stopped for a day unnoticed.)
"""

import argparse
import os
import signal
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.config import Settings, get_settings
from app.enums import TaskKind
from app.gmail_client import Gmail
from app.models import Task
from app.services import chunks, embeddings, gmail_sync, proposals, sweep, tasks

#: Ceiling on the loop's backoff while the database (or anything else under
#: `derive`/`fill`) keeps failing. Long enough not to spam the log through an
#: outage, short enough that sync resumes within a minute of recovery.
MAX_BACKOFF_SECONDS = 60.0


@dataclass(frozen=True)
class Handler:
    """Everything that is particular to one task kind. The rest is shared.

    `owed` is the kind's "what needs doing?" predicate over its `subject`'s
    table (`notes n`, `emails e`, or nothing), owned by the service that owns
    the work. None for a kind that is enqueued explicitly (`tasks.enqueue`)
    rather than derived.
    """

    run: Callable[[Task], object]
    owed: str | None
    owed_params: dict
    #: MUST EXCEED THE SLOWEST RUN, or a live task is re-claimed and runs twice.
    lease: timedelta
    #: Tasks of this kind in flight at once.
    concurrency: int
    max_attempts: int
    #: False → this worker neither derives nor claims the kind. A worker with no
    #: API key must not burn every task through its attempts to `failed`.
    enabled: Callable[[], bool]
    #: Extra cap on a claim beyond free slots — extraction's daily spend
    #: ceiling. None means no cap.
    claim_limit: Callable[[], int] | None = field(default=None)
    subject: tasks.Subject = field(default=tasks.NOTE)


def build_handlers(settings: Settings) -> dict[TaskKind, Handler]:
    # One client for both Gmail kinds: it holds the access token, and httpx's
    # client is safe to share across the pool's threads.
    gmail = Gmail(settings)
    connected = lambda: gmail_sync.is_connected(settings)  # noqa: E731
    return {
        TaskKind.EMBED_NOTE: Handler(
            run=lambda task: chunks.embed_note(task.note_id),
            owed=chunks.STALE_PREDICATE,
            owed_params={"embedding_version": settings.embedding_version},
            lease=timedelta(seconds=settings.embed_lease_seconds),
            # ONE, and it must stay one on Voyage's free tier: `embeddings._pace`
            # holds 3 RPM with a module-level timestamp and no lock, so two
            # threads would both read it as clear and break the limit. A lock
            # would serialise them anyway. Raise this once
            # `voyage_min_request_interval` is 0.
            concurrency=1,
            max_attempts=settings.task_max_attempts,
            enabled=embeddings.is_configured,
        ),
        TaskKind.EXTRACT_NOTE: Handler(
            run=lambda task: proposals.extract_note(task.note_id),
            owed=proposals.EXTRACTION_OWED,
            owed_params={"cutover": settings.extraction_cutover},
            lease=timedelta(seconds=settings.extract_lease_seconds),
            concurrency=settings.extract_concurrency,
            max_attempts=settings.task_max_attempts,
            enabled=lambda: settings.anthropic_configured,
            # Extraction SPENDS (~$0.02 a note); embedding does not. Over the
            # ceiling nothing is claimed and tasks wait for tomorrow — a cap is
            # not an error.
            claim_limit=lambda: max(
                0, settings.extract_daily_limit - tasks.started_today(TaskKind.EXTRACT_NOTE)
            ),
        ),
        # Ingest I3. Free (Gmail's API costs quota, not money). Disabled until
        # `make google-auth` has written a token.
        TaskKind.SYNC_GMAIL: Handler(
            run=lambda task: gmail_sync.sync(gmail),
            owed=gmail_sync.SYNC_OWED,
            owed_params={"interval": settings.gmail_sync_interval_seconds},
            subject=tasks.NONE,
            lease=timedelta(seconds=settings.gmail_sync_lease_seconds),
            concurrency=1,
            max_attempts=settings.task_max_attempts,
            enabled=connected,
        ),
        TaskKind.FETCH_EMAIL_BODY: Handler(
            run=lambda task: gmail_sync.fetch_body(task.email_id, gmail),
            owed=gmail_sync.BODY_OWED,
            owed_params={},
            subject=tasks.EMAIL,
            lease=timedelta(seconds=settings.gmail_body_lease_seconds),
            concurrency=settings.gmail_body_concurrency,
            max_attempts=settings.task_max_attempts,
            enabled=connected,
        ),
        # 026 S5. Enqueued, never derived: a button or `cron` says when.
        TaskKind.AGENT_SWEEP: Handler(
            run=lambda task: sweep.run(task, settings=settings),
            owed=None,
            owed_params={},
            subject=tasks.NONE,
            lease=timedelta(seconds=settings.sweep_lease_seconds),
            concurrency=1,
            # ONE attempt. A retry re-reads and re-pays for the whole run, and
            # the gate would skip most of what it filed anyway; a failed sweep
            # is recorded, and the next trigger is the retry.
            max_attempts=1,
            enabled=lambda: settings.anthropic_configured,
            # Held (0) while a mail sync is owed or running, so a sweep queued
            # on waking reads fresh mail instead of refusing (026 S6).
            claim_limit=lambda: (
                0
                if sweep.held_for_mail(settings)
                else max(0, settings.sweep_daily_limit - tasks.started_today(TaskKind.AGENT_SWEEP))
            ),
        ),
    }


def _log(message: str) -> None:
    stamp = datetime.now(UTC).strftime("%H:%M:%S")
    print(f"{stamp} worker  {message}", flush=True)


class Worker:
    def __init__(
        self,
        handlers: dict[TaskKind, Handler],
        *,
        poll_seconds: float,
        log: Callable[[str], None] = _log,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.handlers = handlers
        self.poll_seconds = poll_seconds
        self.log = log
        self.sleep = sleep
        self.pool = ThreadPoolExecutor(
            max_workers=max(1, sum(h.concurrency for h in handlers.values())),
            thread_name_prefix="task",
        )
        # Touched only by the claiming thread. Pool threads report through the
        # Future, never by mutating this.
        self._inflight: dict[TaskKind, set[Future]] = {k: set() for k in handlers}
        self._last_derive = float("-inf")
        #: Consecutive turns that raised. 0 = healthy.
        self._failures = 0

    # ── one pass ─────────────────────────────────────────────────────────────

    def derive(self) -> int:
        """Create tasks for every owed gap. Rate-limited to once per poll interval
        by the loop, not here, so `--once` and tests can call it directly."""
        created = 0
        for kind, h in self.handlers.items():
            if h.owed is not None and h.enabled():
                created += tasks.derive(
                    kind, h.owed, h.owed_params, max_attempts=h.max_attempts, subject=h.subject
                )
        if created:
            self.log(f"derived {created} task(s)")
        return created

    def fill(self) -> int:
        """Claim into every free slot and submit. Returns how many were submitted."""
        submitted = 0
        for kind, h in self.handlers.items():
            if not h.enabled():
                continue
            self._inflight[kind] = {f for f in self._inflight[kind] if not f.done()}
            free = h.concurrency - len(self._inflight[kind])
            if free <= 0:
                continue
            # Claim only what can start now: the lease clock starts at claim.
            limit = free if h.claim_limit is None else min(free, h.claim_limit())
            for task in tasks.claim(kind, limit, h.lease):
                self._inflight[kind].add(self.pool.submit(self._run_one, h, task))
                submitted += 1
        return submitted

    def in_flight(self) -> list[Future]:
        return [f for s in self._inflight.values() for f in s if not f.done()]

    def _run_one(self, handler: Handler, task: Task) -> str:
        """Run one task on a pool thread. Never raises: every outcome is recorded."""
        about = (
            f" note {task.note_id}"
            if task.note_id
            else f" email {task.email_id}"
            if task.email_id
            else ""
        )
        label = f"{task.kind.value} #{task.id}{about} (attempt {task.attempts})"
        if task.attempts > task.max_attempts:
            # Its worker died holding it on the last attempt.
            tasks.exhaust(task)
            self.log(f"{label}: failed — abandoned on its final attempt")
            return "exhausted"

        started = time.monotonic()
        try:
            handler.run(task)
        except Exception as exc:  # noqa: BLE001 — recorded, retried; the loop must survive
            error = f"{type(exc).__name__}: {exc}"
            held = tasks.fail(task, error)
            final = task.attempts >= task.max_attempts
            if not held:
                self.log(f"{label}: error after losing its lease — not recorded: {error}")
            else:
                self.log(f"{label}: {'FAILED' if final else 'will retry'} — {error}")
            return "failed" if final else "retry"

        elapsed = time.monotonic() - started
        if not tasks.complete(task):
            # Ran past its lease and was re-claimed. The work is done (and may be
            # done twice — delivery is at-least-once); the other claim owns the row.
            self.log(f"{label}: finished in {elapsed:.1f}s after losing its lease")
            return "stale"
        self.log(f"{label}: done in {elapsed:.1f}s")
        return "done"

    # ── loops ────────────────────────────────────────────────────────────────

    def step(self) -> None:
        """One turn of the long-running loop."""
        now = time.monotonic()
        if now - self._last_derive >= self.poll_seconds:
            self.derive()
            self._last_derive = now

        if self.fill():
            return  # claimed something; go straight back for more
        running = self.in_flight()
        if running:
            # Grab-next-when-done: wake the moment any slot frees.
            wait(running, timeout=self.poll_seconds, return_when=FIRST_COMPLETED)
        else:
            self.sleep(self.poll_seconds)

    def guarded_step(self) -> float:
        """`step`, surviving any error in it. Returns the backoff slept (0 if healthy).

        Only the loop's own errors reach here — a task's are recorded by
        `_run_one`. `_last_derive` is set only after `derive` returns, so a turn
        that failed mid-derive derives again on the next one.
        """
        try:
            self.step()
        except Exception as exc:  # noqa: BLE001 — an outage must not end the process
            self._failures += 1
            delay = min(self.poll_seconds * 2 ** (self._failures - 1), MAX_BACKOFF_SECONDS)
            self.log(
                f"loop error ({self._failures} in a row), retrying in {delay:g}s — "
                f"{type(exc).__name__}: {exc}"
            )
            self.sleep(delay)
            return delay
        if self._failures:
            self.log(f"recovered after {self._failures} failed turn(s)")
            self._failures = 0
        return 0.0

    def run_forever(self) -> None:
        names = ", ".join(
            f"{k.value}{'' if h.enabled() else ' (disabled: not configured)'}"
            for k, h in self.handlers.items()
        )
        self.log(f"started — {names}; polling every {self.poll_seconds:g}s")
        while True:
            self.guarded_step()

    def drain(self) -> None:
        """Derive once, then run everything due until nothing is left. `--once`."""
        self.derive()
        while True:
            submitted = self.fill()
            running = self.in_flight()
            if not submitted and not running:
                return
            if not submitted:
                wait(running, return_when=FIRST_COMPLETED)


def _interrupt(_signum, _frame) -> None:
    """SIGTERM — `make dev`'s `kill 0` — is handled exactly like Ctrl-C."""
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the task worker.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="derive, drain what is due, exit")
    mode.add_argument("--status", action="store_true", help="print task counts and exit")
    args = parser.parse_args(argv)

    if args.status:
        counts = tasks.counts()
        if not counts:
            print("no tasks")
        for kind, by_status in counts.items():
            print(f"{kind:14} " + "  ".join(f"{s} {n}" for s, n in by_status.items()))
        return 0

    settings = get_settings()
    worker = Worker(build_handlers(settings), poll_seconds=settings.worker_poll_seconds)

    if args.once:
        worker.drain()
        return 0

    signal.signal(signal.SIGTERM, _interrupt)
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        n = len(worker.in_flight())
        worker.log(f"stopping — {n} task(s) in flight will be re-claimed when their leases expire")
        # Abrupt on purpose — see the module docstring. A normal exit would join
        # the pool's threads and wait out every in-flight call first.
        os._exit(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

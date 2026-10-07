"""The work queue — derive, claim, finish.  OWNER: Phase E, Commit 0c.

Design and rejected alternatives: `requirements/processing_pipeline.md` §7.
This module is the MECHANICS every task kind shares; what differs per kind
(what is owed, the lease, concurrency, a spend ceiling) is policy, and lives
in `app.worker.HANDLERS`. Mechanics are kept in one place because they are the
part that passes its tests and then double-runs a task under real concurrency.

The lifecycle, one write per step:

    derive    INSERT a pending row for every owed note no task covers
    claim     pending/running + due  ->  running, attempts+1, run_after = lease
    complete  running -> done
    fail      running -> pending (retry already armed) | failed (out of attempts)

── the lease is armed at claim time ─────────────────────────────────────────
Claiming does not just mark a task running — it schedules the retry. A worker
that crashes writes nothing and does not need to: once `run_after` passes, the
row is claimable again. One mechanism covers a caught failure and a crash. It
is the visibility-timeout model SQS uses.

── `attempts` is a fencing token ────────────────────────────────────────────
A worker whose lease ran out may still be running, and another worker may have
re-claimed its task. When the first one finishes, its `complete` or `fail` must
not overwrite the second one's claim. So both are conditional on `attempts`
still being the value this worker claimed at: a stale worker's write matches
nothing, and it is told so.
"""

from datetime import timedelta

from psycopg.types.json import Jsonb

from app.db import execute, get_conn, query, query_one
from app.enums import TaskKind
from app.models import Task

#: When a note's text last changed: Granola's clock when it has one, else when
#: the row was made (a note typed into the app has no external clock). Not
#: `updated_at`, which moves on every write — including our own stamps.
TEXT_CHANGED_AT = "coalesce(n.source_updated_at, n.created_at)"

#: A task COVERS a note when the work is in hand, or when that version of the
#: note's text has already had its attempts. A `done` task covers nothing: its
#: effect is the stamp it left, which already makes the predicate false — and if
#: the predicate is true again, the work is genuinely owed again.
_COVERED = f"""
    EXISTS (
      SELECT 1 FROM tasks t
      WHERE t.kind = %(kind)s AND t.note_id = n.id
        AND (
          t.status IN ('pending', 'running')
          OR (t.status = 'failed' AND t.created_at >= {TEXT_CHANGED_AT})
        )
    )
"""


def derive(kind: TaskKind, owed: str, params: dict, *, max_attempts: int) -> int:
    """Create a pending task for every note `owed` selects that no task covers.

    THIS IS THE RECONCILER, run every pass. Work is derived from `notes`, so
    nothing that writes a note has to remember to enqueue, and a worker that was
    down for a day loses nothing — the next pass finds all of it.

    `owed` is a SQL predicate over `notes n`, owned by the service that owns
    the kind (`chunks.STALE_PREDICATE`, `proposals.EXTRACTION_OWED`). Returns
    how many tasks were created.

    `ON CONFLICT DO NOTHING` against the partial unique index is what makes two
    concurrent derives safe: the same gap found twice is inserted once.
    """
    sql = f"""
        INSERT INTO tasks (kind, note_id, max_attempts)
        SELECT %(kind)s, n.id, %(max_attempts)s
        FROM notes n
        WHERE ({owed}) AND NOT {_COVERED}
        ON CONFLICT DO NOTHING
    """
    with get_conn() as conn:
        cur = conn.execute(sql, {**params, "kind": kind.value, "max_attempts": max_attempts})
        return cur.rowcount


def enqueue(
    kind: TaskKind,
    note_id: int | None = None,
    *,
    payload: dict | None = None,
    max_attempts: int = 3,
) -> Task | None:
    """Create one task explicitly. For kinds that are not derived from notes.

    None when a live task for this (kind, note) already exists — the same
    no-op `derive` relies on, not an error.
    """
    row = execute(
        """
        INSERT INTO tasks (kind, note_id, payload, max_attempts)
        VALUES (%(kind)s, %(note_id)s, %(payload)s, %(max_attempts)s)
        ON CONFLICT DO NOTHING
        RETURNING *
        """,
        {
            "kind": kind.value,
            "note_id": note_id,
            "payload": Jsonb(payload or {}),
            "max_attempts": max_attempts,
        },
    )
    return Task.model_validate(row) if row else None


def claim(kind: TaskKind, limit: int, lease: timedelta) -> list[Task]:
    """Take up to `limit` due tasks of one kind. One statement, however many rows.

    `running` rows are claimable once past due: their worker died, or ran past
    its lease. The new lease is `lease * 2^(attempts before this one)`, so the
    lease doubles per attempt — and because a caught failure keeps the lease it
    was claimed with, that doubling is also the retry backoff.

    `FOR UPDATE SKIP LOCKED` is what lets N workers claim at once: each skips
    rows another is mid-claim on rather than waiting for them. CLAIM ONLY WHAT
    CAN START NOW — the lease clock starts here, and a task queued behind a full
    pool burns it waiting.

    A returned task with `attempts > max_attempts` was abandoned on its last
    attempt. The caller must `exhaust` it, not run it.
    """
    if limit <= 0:
        return []
    sql = """
        UPDATE tasks t
        SET status = 'running',
            attempts = t.attempts + 1,
            run_after = now() + %(lease)s * power(2, t.attempts),
            updated_at = now()
        WHERE t.id IN (
          SELECT id FROM tasks
          WHERE kind = %(kind)s
            AND status IN ('pending', 'running')
            AND run_after <= now()
          ORDER BY run_after, id
          FOR UPDATE SKIP LOCKED
          LIMIT %(limit)s
        )
        RETURNING t.*
    """
    with get_conn() as conn:
        rows = conn.execute(sql, {"kind": kind.value, "limit": limit, "lease": lease}).fetchall()
    return [Task.model_validate(r) for r in rows]


def complete(task: Task) -> bool:
    """Mark done. False if this worker no longer holds the task (see fencing)."""
    return _finish(task, "status = 'done', last_error = NULL")


def fail(task: Task, error: str) -> bool:
    """Record a caught failure. ONE WRITE: the retry was armed at claim time.

    Back to `pending` with the same `run_after`, or `failed` when this was the
    last attempt. Setting status costs nothing — the error is being written
    anyway — and keeps "running" distinguishable from "waiting to retry".
    """
    return _finish(
        task,
        "status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'pending' END, "
        "last_error = %(error)s",
        error=error[:4000],
    )


def exhaust(task: Task) -> bool:
    """Fail a task abandoned on its final attempt, without running it again.

    Its worker died holding it, so nothing recorded why; say so rather than
    leaving `last_error` blank on a failed row.
    """
    return _finish(
        task,
        "status = 'failed', last_error = coalesce(last_error || E'\\n', '') || %(error)s",
        error="abandoned: lease expired on the final attempt (worker died or ran past its lease)",
    )


def _finish(task: Task, assignments: str, **params) -> bool:
    row = execute(
        f"""
        UPDATE tasks SET {assignments}, updated_at = now()
        WHERE id = %(id)s AND status = 'running' AND attempts = %(attempts)s
        RETURNING id
        """,
        {"id": task.id, "attempts": task.attempts, **params},
    )
    return row is not None


def started_today(kind: TaskKind) -> int:
    """Tasks of this kind done today, plus those in flight. The spend meter.

    In flight counts because a ceiling that only sees completions lets a full
    pool overshoot it by the pool size. Day boundary is the database's.
    """
    row = query_one(
        """
        SELECT count(*) AS n FROM tasks
        WHERE kind = %(kind)s
          AND (status = 'running'
               OR (status = 'done' AND updated_at >= date_trunc('day', now())))
        """,
        {"kind": kind.value},
    )
    return int(row["n"]) if row else 0


def counts() -> dict[str, dict[str, int]]:
    """{kind: {status: n}} — what `python -m app.worker --status` prints."""
    out: dict[str, dict[str, int]] = {}
    for r in query("SELECT kind, status, count(*) AS n FROM tasks GROUP BY 1, 2 ORDER BY 1, 2"):
        out.setdefault(r["kind"], {})[r["status"]] = int(r["n"])
    return out

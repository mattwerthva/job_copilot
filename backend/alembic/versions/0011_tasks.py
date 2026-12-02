"""tasks — the work queue for per-note embedding and extraction

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-06

Phase E Commit 0c. Design and rejected alternatives in
`requirements/013_processing_pipeline.md` §7; the short version is below.

── a row per attempt-able unit, derived rather than enqueued ────────────────
The worker DERIVES these rows: each pass, every task kind runs its "what is
owed?" query over `notes` and inserts a task for each gap no task covers. So
nothing at write time (`services/granola.py`) touches this table, and there is
no dual-write to get out of step. The row exists for what a derived query
cannot say: how many times this was tried and why it failed.

── run_after is the due time AND the lease ──────────────────────────────────
Claiming a task sets `status = 'running'` and pushes `run_after` out by the
lease in the same UPDATE. A worker that crashes writes nothing and needs to
write nothing: once `run_after` passes, the row is claimable again. That is why
there is no `claimed_at` column and no stuck-task sweeper.

── the partial unique index is what makes derivation idempotent ─────────────
`(kind, note_id) WHERE status IN ('pending', 'running')`: two workers deriving
the same gap at once collide, and the second insert is a no-op. A note may
still hold one running task and one pending one — an edit that lands mid-run
deserves its own pass. Done and failed rows are history and do not collide.

`kind` and `status` are app-layer enums (`TaskKind`, `TaskStatus`), not DB
enums — same invariant as every other closed set here.
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE tasks (
            id           BIGSERIAL   PRIMARY KEY,
            kind         TEXT        NOT NULL,                 -- enum TaskKind
            note_id      INTEGER     REFERENCES notes(id) ON DELETE CASCADE,
            payload      JSONB       NOT NULL DEFAULT '{}',    -- kinds needing more than a note
            status       TEXT        NOT NULL DEFAULT 'pending', -- enum TaskStatus
            attempts     INTEGER     NOT NULL DEFAULT 0,
            max_attempts INTEGER     NOT NULL DEFAULT 3,
            last_error   TEXT,
            run_after    TIMESTAMPTZ NOT NULL DEFAULT now(),   -- due time, and the lease
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)

    op.execute("""
        CREATE UNIQUE INDEX tasks_one_live_per_note_idx
            ON tasks (kind, note_id)
            WHERE status IN ('pending', 'running')
    """)

    # The claim scan: due work of one kind, oldest due first.
    op.execute("""
        CREATE INDEX tasks_claimable_idx
            ON tasks (kind, run_after)
            WHERE status IN ('pending', 'running')
    """)

    # "Does any task cover this note?" — asked for every candidate on every pass.
    op.execute("CREATE INDEX tasks_note_idx ON tasks (note_id, kind)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tasks")

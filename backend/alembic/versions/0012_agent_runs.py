"""agent_runs, agent_steps — the trace of every tool-loop run

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-15

Phase E Commit 1 (`requirements/012_phase_e_plan.md`). The audit trail is what
makes a failed agent run diagnosable after the fact: which tools it chose, with
what input, what came back, how long each took, and how the run ended.

── one row per run, one per STEP — and a model call is a step ───────────────
`agent_steps` holds model calls AND tool calls, told apart by `kind`. A model
row carries its stop reason and token usage; a tool row carries the call and
its result. Recording model calls per iteration, not just a run total, is what
shows the loop's cost curve: every iteration resends the whole history, so
iteration n costs roughly n times the first.

── the full tool result is stored, not only its size ────────────────────────
The first question about a bad answer is "what did the model actually see?",
and only the text answers it. It is data already in this database.

── how a run ended is an explicit status ────────────────────────────────────
`status` is `running` until one terminal state is written: completed, cap_hit,
max_tokens, refused or error (enum `AgentRunStatus`). `cap_hit` in particular
is never folded into `completed` — a cap that reports success on partial work is
worse than no cap.

── task_id is nullable on purpose ───────────────────────────────────────────
Commit 1's runs are interactive and have no task. Commit 3's sweep runs as a
task kind on the 0c worker and hangs its run off the task row. SET NULL rather
than CASCADE: a pruned task must not take its run's audit trail with it.
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE agent_runs (
            id                          BIGSERIAL PRIMARY KEY,
            task_id                     BIGINT REFERENCES tasks(id) ON DELETE SET NULL,
            prompt                      TEXT NOT NULL,
            allowlist                   TEXT[] NOT NULL,
            model                       TEXT NOT NULL,
            max_iterations              INTEGER NOT NULL,
            status                      TEXT NOT NULL DEFAULT 'running', -- enum AgentRunStatus
            iterations                  INTEGER NOT NULL DEFAULT 0,
            input_tokens                INTEGER NOT NULL DEFAULT 0,
            output_tokens               INTEGER NOT NULL DEFAULT 0,
            cache_read_input_tokens     INTEGER NOT NULL DEFAULT 0,
            cache_creation_input_tokens INTEGER NOT NULL DEFAULT 0,
            final_text                  TEXT,
            error                       TEXT,
            started_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at                 TIMESTAMPTZ
        )
    """)

    op.execute("""
        CREATE TABLE agent_steps (
            id                          BIGSERIAL PRIMARY KEY,
            run_id                      BIGINT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            seq                         INTEGER NOT NULL,  -- order within the run
            iteration                   INTEGER NOT NULL,  -- which model call it belongs to
            kind                        TEXT NOT NULL,  -- enum AgentStepKind: model | tool
            duration_ms                 INTEGER NOT NULL,
            -- model steps
            stop_reason                 TEXT,
            text                        TEXT,  -- visible text of that turn
            input_tokens                INTEGER,
            output_tokens               INTEGER,
            cache_read_input_tokens     INTEGER,
            cache_creation_input_tokens INTEGER,
            -- tool steps
            tool_name                   TEXT,
            tool_use_id                 TEXT,
            tool_input                  JSONB,
            result                      TEXT,  -- in full: what the model saw
            result_chars                INTEGER,
            is_error                    BOOLEAN,
            error                       TEXT,  -- reason code when is_error
            created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (run_id, seq)
        )
    """)

    # "Show me the recent runs" and "how often does the cap hit?"
    op.execute("CREATE INDEX agent_runs_started_idx ON agent_runs (started_at DESC)")
    op.execute("CREATE INDEX agent_runs_task_idx ON agent_runs (task_id) WHERE task_id IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_steps")
    op.execute("DROP TABLE IF EXISTS agent_runs")

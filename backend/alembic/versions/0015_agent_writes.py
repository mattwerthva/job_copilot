"""agent_suggestions, and field_proposals.agent_run_id — the agent's two outputs

Revision ID: 0015
Revises: 0014
Create Date: 2026-10-15

Phase E Commit 2 (`requirements/012_phase_e_plan.md`). The agent gets two write
tools, and neither writes pipeline state. Each writes a row a human decides on.

── field_proposals.agent_run_id ─────────────────────────────────────────────
`propose_field_change` goes through the same `create_from_extraction` path as
Phase B's extraction, so an agent proposal and an extracted one are the same
kind of row. This column is the only difference: NULL for extraction, the run's
id for the agent, so a proposal can be traced back to the trace that filed it.
SET NULL, not CASCADE: pruning a run must not delete a decision a human made.

── agent_suggestions ────────────────────────────────────────────────────────
The work items that are not a field value: follow up, change a status, prep.
`ExtractableField` excludes `status` on purpose, so without this table those
have nowhere to go. Same lifecycle as a proposal: pending → done | dismissed.

`dedup_key` is what keeps a scheduled sweep from filing the same follow-up
every night. At most one PENDING row per (opportunity, dedup_key), enforced by
a partial unique index, so a race between two runs cannot double-file either.
A resolved row suppresses a repeat until something new happens on the
opportunity; that rule needs dates, so it lives in `services/suggestions.py`.

`evidence` is a list of {note_id, quote}, each quote checked against its note
by the tool before the row is written. It may be empty: "quiet for 21 days" is
a fact about dates, not something a conversation said.
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE field_proposals
            ADD COLUMN agent_run_id BIGINT REFERENCES agent_runs(id) ON DELETE SET NULL
    """)

    op.execute("""
        CREATE TABLE agent_suggestions (
            id              BIGSERIAL PRIMARY KEY,
            opportunity_id  INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
            agent_run_id    BIGINT REFERENCES agent_runs(id) ON DELETE SET NULL,
            kind            TEXT NOT NULL,   -- enum SuggestionKind
            dedup_key       TEXT NOT NULL,   -- see SuggestionKind
            title           TEXT NOT NULL,
            rationale       TEXT NOT NULL,
            evidence        JSONB NOT NULL DEFAULT '[]',  -- [{"note_id": n, "quote": "..."}]
            payload         JSONB NOT NULL DEFAULT '{}',  -- kind-specific, e.g. {"to_status"}
            status          TEXT NOT NULL DEFAULT 'pending',  -- enum SuggestionStatus
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at     TIMESTAMPTZ
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX agent_suggestions_one_pending
            ON agent_suggestions (opportunity_id, dedup_key) WHERE status = 'pending'
    """)
    op.execute(
        "CREATE INDEX agent_suggestions_status_idx ON agent_suggestions (status, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_suggestions")
    op.execute("ALTER TABLE field_proposals DROP COLUMN IF EXISTS agent_run_id")

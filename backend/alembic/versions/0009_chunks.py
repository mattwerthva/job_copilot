"""transcript chunks and their embeddings

Revision ID: 0009
Revises: 0008
Create Date: 2026-09-03

Phase C Commit 5 (`requirements/007_phase_c_plan.md`). `pgvector` has been installed
and unused since the baseline (`schema.sql:25`, "unused in MVP; the AI phase
needs it"). This is the AI phase.

── the dimension is frozen here, and that is the whole trap ─────────────────
A query and a document must be embedded by the SAME model to be comparable, AND
that model's output width must equal this column's. Changing the embedding model
is therefore a NEW MIGRATION plus a full re-embed — never a config change.

`embedding_model` and `embedding_version` are stored per row so "what still
needs embedding?" is a query rather than a guess. That is `strategy.md` §4's
processing-state column, and the identical lesson to `notes.extraction_version`:
the gate cannot see our own pipeline changing, so version the pipeline.

── no ANN index, and the reason is not just size ────────────────────────────
~1,122 chunks measured. An exact scan is sub-millisecond, so HNSW or IVFFlat
would be a default-decision rather than an evidence-based one.

The better reason: exact search returns the TRUE nearest neighbours by
definition, so any recall failure during Commit 6 is attributable to chunking or
embedding and never to the index. Adding an approximation while the chunking
strategy is still being tuned would put an approximation inside the measuring
instrument. Revisit past ~100K chunks.

── chunks are derived, so they cascade ──────────────────────────────────────
A chunk is a function of a note's transcript. Deleting the note must delete
them; re-chunking replaces them wholesale. Nothing here is a source of truth,
which is why there is no `source` provenance column: the provenance is the note.
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

#: Frozen at column-definition time. See the note above — this is not a setting.
EMBEDDING_DIM = 1024


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute(f"""
        CREATE TABLE chunks (
            id                 SERIAL PRIMARY KEY,
            note_id            INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            -- Denormalised from the note so the retrieval pre-filter is one
            -- index lookup rather than a join. Kept in step by re-chunking,
            -- which is wholesale.
            opportunity_id     INTEGER REFERENCES opportunities(id) ON DELETE CASCADE,
            ordinal            INTEGER NOT NULL,
            content            TEXT NOT NULL,
            overlap_turns      INTEGER NOT NULL DEFAULT 0,
            embedding          vector({EMBEDDING_DIM}),
            embedding_model    TEXT,
            embedding_version  INTEGER,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (note_id, ordinal)
        )
    """)

    # The retrieval pre-filter (Commit 6) narrows by scope BEFORE the vector
    # search runs, so these two are the ones that matter. No vector index — see
    # the module docstring.
    op.execute("CREATE INDEX chunks_opportunity_id_idx ON chunks (opportunity_id)")
    op.execute("CREATE INDEX chunks_note_id_idx ON chunks (note_id)")

    op.execute("ALTER TABLE notes ADD COLUMN embedded_at TIMESTAMPTZ")
    op.execute("ALTER TABLE notes ADD COLUMN embedding_version INTEGER")
    op.execute("CREATE INDEX notes_embedding_version_idx ON notes (embedding_version)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS notes_embedding_version_idx")
    op.execute("ALTER TABLE notes DROP COLUMN IF EXISTS embedding_version")
    op.execute("ALTER TABLE notes DROP COLUMN IF EXISTS embedded_at")
    op.execute("DROP TABLE IF EXISTS chunks")

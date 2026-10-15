"""briefs — every prep brief written, with a fingerprint of what it read

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-15

Phase C left the brief unstored on purpose: its inputs change, and a stored
brief with no record of what it was built from is a fact with no provenance.
This table stores it WITH that record, which is what answers the objection.

── what it read is stored as content fingerprints, not timestamps ────────────
`note_fingerprints` maps each note id the brief read to an md5 of the text it
saw (title, date, summary, typed notes, transcript). `notes.updated_at` cannot
do this job: it moves on every embedding and extraction stamp, so a brief would
read as stale after every worker pass without a word of it having changed. A
hash moves only when the text the model saw moves. `email_ids` is enough for
emails — they are append-only.

Profile documents are not fingerprinted. They are the same for every brief, and
a profile edit is not news about this opportunity.

── every attempt is a row ───────────────────────────────────────────────────
Inserted `running` when the stream opens, closed `completed` or `error` (enum
`BriefStatus`). A closed tab closes the row as an error. Only `completed` rows
are ever shown as "the latest brief"; the rest are a record that money was
spent, and on what.
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE briefs (
            id                          BIGSERIAL PRIMARY KEY,
            opportunity_id              INTEGER NOT NULL
                                        REFERENCES opportunities(id) ON DELETE CASCADE,
            status                      TEXT NOT NULL DEFAULT 'running', -- enum BriefStatus
            text                        TEXT NOT NULL DEFAULT '',
            model                       TEXT,
            input_tokens                INTEGER,
            output_tokens               INTEGER,
            cache_read_input_tokens     INTEGER,
            cache_creation_input_tokens INTEGER,
            -- what it read
            note_fingerprints           JSONB NOT NULL,  -- {"<note id>": "<md5>"}
            email_ids                   INTEGER[] NOT NULL,
            dropped_transcripts         INTEGER[] NOT NULL,
            estimated_tokens            INTEGER NOT NULL,
            error                       TEXT,
            created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at                 TIMESTAMPTZ
        )
    """)
    op.execute("CREATE INDEX briefs_opportunity_idx ON briefs (opportunity_id, created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS briefs")

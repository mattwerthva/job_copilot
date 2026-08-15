"""cache the Granola folder and note URL on notes

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-15

Granola organises notes into folders whose leaf names follow
`{company} - {POC}` — the same shape as this app's Add-Opportunity form — under
funnel-ish parents (`Jobs Active`, `Applying`, `Applied`, `Jobs Not Selected`).
That makes the leaf folder a strong HINT about which opportunity a synced
meeting belongs to. A hint, never a requirement: not every note has a folder
(2 of 6 sampled had none), and attaching stays a human decision.

Stores the folder **id** as the identity and the name as a cache:

  external_folder_id    fol_... — stable across renames
  external_folder_name  the label at last sync, for display only

Keying on the name would silently orphan every association the moment the user
renames a folder in Granola — and renaming is exactly what happens as an
opportunity progresses ("tbd - Sam Ortiz" becoming a real company name).
Key on the id and a rename is a non-event: the next sync refreshes the cached
name and nothing else moves. Same lesson as the sync cursor — never build
identity on a mutable value.

Only the LEAF folder is stored. The funnel-level parent is deliberately
ignored: this app's `opportunities.status` owns pipeline stage, and importing a
second, divergent source of truth for it would invite exactly the drift the DB
is meant to end.

Also caches `web_url` (https://notes.granola.ai/d/<uuid>), a deep link back to
the note in Granola, so the UI can offer "open in Granola" without a lookup.

All three columns are nullable and additive; downgrade simply drops them.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE notes
            ADD COLUMN external_folder_id   TEXT,
            ADD COLUMN external_folder_name TEXT,
            ADD COLUMN web_url              TEXT
        """
    )
    # Supports "which synced notes belong to this Granola folder?" — the lookup
    # behind future attach suggestions. Partial: most rows are manual and NULL.
    op.execute(
        "CREATE INDEX notes_external_folder_id_idx ON notes (external_folder_id) "
        "WHERE external_folder_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS notes_external_folder_id_idx")
    op.execute(
        """
        ALTER TABLE notes
            DROP COLUMN external_folder_id,
            DROP COLUMN external_folder_name,
            DROP COLUMN web_url
        """
    )

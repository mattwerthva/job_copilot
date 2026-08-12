"""baseline — the pre-Alembic schema (WP0.2 snapshot)

Revision ID: 0001
Revises:
Create Date: 2026-08-09

This is the starting point of migration history. It replays the frozen
`app/schema.sql` snapshot so a brand-new database arrives at the exact state the
project had before Alembic was adopted.

Existing databases (dev, anyone's local) already have this schema, so they are
NOT upgraded through here — they were `alembic stamp 0001`-ed to mark the
baseline as already applied. Only fresh databases actually run `upgrade()`.

Reads the DDL from schema.sql (DRY) rather than duplicating ~200 lines. That
file is frozen as of this revision; all later changes are their own revisions.
"""

from pathlib import Path

from alembic import op

# revision identifiers, used by Alembic.
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA_SQL = Path(__file__).resolve().parents[2] / "app" / "schema.sql"

# Reverse dependency order — used only by downgrade().
_TABLES = ("sync_state", "status_changes", "emails", "notes", "contacts", "opportunities")


def upgrade() -> None:
    op.execute(_SCHEMA_SQL.read_text())


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS set_updated_at() CASCADE")

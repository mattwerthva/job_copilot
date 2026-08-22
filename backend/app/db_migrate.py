"""Programmatic Alembic runner — shared by `app.seed` and the test suite.

Wraps the Alembic Python API so dev tooling doesn't shell out to the CLI. The
connection URL still comes from `app.config` (see `alembic/env.py`), so whichever
database the settings point at is the one that gets migrated.
"""

from pathlib import Path

from alembic.config import Config

from alembic import command

_BACKEND_DIR = Path(__file__).resolve().parents[1]


def _config() -> Config:
    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    # Make script discovery + app import work regardless of the caller's cwd.
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    cfg.set_main_option("prepend_sys_path", str(_BACKEND_DIR))
    return cfg


def upgrade_head() -> None:
    """Bring the configured database up to the latest revision (idempotent)."""
    command.upgrade(_config(), "head")


def reset() -> None:
    """Drop every app table (incl. `alembic_version`), then rebuild to head.

    A clean-slate rebuild for the test database. **Destructive.**

    Guarded independently of its callers: this is the function that actually
    issues the DROPs, so protecting it protects every entry point, including
    ones that don't exist yet. Only databases named `*_test` may be reset
    (`app.dbsafety`) — there is no override.
    """
    from app import dbsafety
    from app.config import get_settings
    from app.db import get_conn

    dbsafety.require_disposable(get_settings().database_url, "DROP every table in")

    with get_conn() as conn:
        # Asked of the catalog, not a list maintained by hand. A hardcoded tuple
        # silently skips any table added later — migration 0005 added `companies`
        # and every test then failed on "relation already exists", because the
        # rebuild left the previous run's table standing. "Drop every table" has
        # to mean every table, or the next migration re-learns this.
        #
        # CASCADE handles the FK ordering that the hardcoded list was encoding by
        # hand, so dependency order stops being something to get right.
        tables = [
            row["tablename"]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
            ).fetchall()
        ]
        for table in tables:
            conn.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
        conn.execute("DROP FUNCTION IF EXISTS set_updated_at() CASCADE")
    upgrade_head()

"""Apply `app/schema.sql` to the configured database.

    cd backend
    uv run python -m app.apply_schema            # create anything missing (safe, idempotent)
    uv run python -m app.apply_schema --reset    # DROP every table first, then create

`--reset` is destructive and asks for nothing — it is a dev tool. The schema
itself is written with CREATE ... IF NOT EXISTS, so the default run never
destroys data and can be re-run after every pull.
"""

import sys
from pathlib import Path

from app.config import get_settings
from app.db import get_conn

SCHEMA_PATH = Path(__file__).parent / "schema.sql"

# Reverse dependency order.
_TABLES = ("sync_state", "status_changes", "emails", "notes", "contacts", "opportunities")


def _drop_all() -> None:
    with get_conn() as conn:
        for table in _TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    print(f"  dropped: {', '.join(_TABLES)}")


def apply_schema(reset: bool = False) -> None:
    settings = get_settings()
    print(f"Applying schema to {settings.database_url}")
    if reset:
        print("  --reset: dropping existing tables")
        _drop_all()
    ddl = SCHEMA_PATH.read_text()
    with get_conn() as conn:
        conn.execute(ddl)
    print("  schema applied")


def main() -> None:
    reset = "--reset" in sys.argv
    try:
        apply_schema(reset=reset)
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {exc}", file=sys.stderr)
        print(
            "Is Postgres up?  docker compose -p job_copilot up -d\n"
            "Is backend/.env present?  cp backend/.env.example backend/.env",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()

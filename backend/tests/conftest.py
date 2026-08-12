"""Shared pytest setup for the backend suite.

The whole suite runs against ONE test database — `job_copilot_test` by default,
overridable with `JOB_COPILOT_TEST_DATABASE_URL`. It is created if missing and
the schema is applied once per session, so a fresh clone can run

    docker compose -p job_copilot up -d && cd backend && uv run pytest

with no manual `CREATE DATABASE` step.

Why this file exists at all: `app.config.get_settings` is `lru_cache`d, so the
`DATABASE_URL` override has to land *before* any test module imports `app.*`.
pytest imports `conftest.py` before collecting test modules, which is the only
reliable hook for that. Individual modules should read `TEST_DATABASE_URL` from
here rather than hardcoding a connection string.

The dev database (`job_copilot`) is never touched by tests.
"""

import os
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest

DEFAULT_TEST_DATABASE_URL = "postgresql://dev:devpass@localhost:5435/job_copilot_test"
TEST_DATABASE_URL = os.environ.get("JOB_COPILOT_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)

# Must happen at import time, before `app.config` caches its settings.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL


def _ensure_test_database_exists() -> None:
    """CREATE DATABASE the test DB if it isn't there yet.

    Connects to the server's `postgres` maintenance database, since you cannot
    create a database from inside the one you're creating.
    """
    parsed = urlparse(TEST_DATABASE_URL)
    db_name = parsed.path.lstrip("/")
    admin_url = urlunparse(parsed._replace(path="/postgres"))

    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone()
        if not exists:
            # Identifiers can't be parameterized; db_name comes from our own
            # config, not user input.
            conn.execute(f'CREATE DATABASE "{db_name}"')


@pytest.fixture(scope="session", autouse=True)
def _test_database() -> None:
    """Create the test database and apply the schema once for the session."""
    _ensure_test_database_exists()

    # Imported lazily: the env override above must be in place first.
    from app import db_migrate
    from app.config import get_settings

    get_settings.cache_clear()
    assert get_settings().database_url == TEST_DATABASE_URL, (
        "tests must not run against the dev database"
    )
    # Rebuild the test DB by running the real Alembic migrations (0001 baseline →
    # head), so the suite exercises the same migration path a fresh deploy takes.
    db_migrate.reset()

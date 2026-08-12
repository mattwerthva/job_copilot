"""Thin Postgres access layer (psycopg 3). No ORM — services own their SQL.

Contract for every service module:
  * Use `query()` for SELECT, `execute()` for INSERT/UPDATE/DELETE (RETURNING ok).
  * ALWAYS use %s / %(name)s placeholders — never f-string SQL.
  * Rows come back as plain dicts, which Pydantic `Model(**row)` consumes directly.
  * Multi-statement work that must be atomic uses `transaction()`.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """Short-lived autocommit connection yielding dict rows.

    Autocommit is fine for the single-statement helpers below. For anything that
    must be atomic (e.g. update opportunity + log the status change), use
    `transaction()` instead.
    """
    settings = get_settings()
    with psycopg.connect(settings.database_url, autocommit=True, row_factory=dict_row) as conn:
        yield conn


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """Connection wrapped in a single transaction — commits on exit, rolls back on error."""
    settings = get_settings()
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        with conn.transaction():
            yield conn


def query(sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
    """Run a SELECT and return every row as a dict."""
    with get_conn() as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall()


def query_one(sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
    """Run a SELECT and return the first row, or None."""
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
    """Run an INSERT/UPDATE/DELETE. Returns the first RETURNING row when present."""
    with get_conn() as conn:
        cur = conn.execute(sql, params)
        if cur.description:
            return cur.fetchone()
        return None


def db_healthy() -> tuple[bool, str]:
    """(connected, detail) — used by /api/health. Never raises."""
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
        return True, "connected"
    except Exception as exc:  # noqa: BLE001 — health must never raise
        return False, f"unavailable: {exc}"

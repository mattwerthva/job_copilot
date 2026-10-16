"""Migration 0014 — the stage rename (Phase E Commit 0d).

The one way this migration can lose data is order. Run `applying → applied`
first and both groups become `screening` in the second step, with nothing left
to tell them apart. These tests step the test database back to 0013, write rows
in the old words, and check what comes out.

The fictional cast only (`CLAUDE.md`).
"""

from collections.abc import Iterator

import psycopg
import pytest

from alembic import command
from app import db, db_migrate
from tests.conftest import TEST_DATABASE_URL


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _at_0013() -> Iterator[None]:
    """Each test starts at 0013 with empty tables and leaves the database at
    head, so the rest of the suite never sees an old schema."""
    db_migrate.reset()
    command.downgrade(db_migrate._config(), "0013")
    yield
    db_migrate.reset()


def _opportunity(company: str, status: str) -> int:
    co = db.execute("INSERT INTO companies (name) VALUES (%s) RETURNING id", (company,))
    row = db.execute(
        "INSERT INTO opportunities (company_id, status) VALUES (%s, %s) RETURNING id",
        (co["id"], status),
    )
    return row["id"]


def _change(opp: int, from_status: str | None, to_status: str) -> None:
    db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status) VALUES (%s, %s, %s)",
        (opp, from_status, to_status),
    )


def _statuses() -> dict[int, str]:
    return {r["id"]: r["status"] for r in db.query("SELECT id, status FROM opportunities")}


def _changes() -> list[tuple]:
    rows = db.query("SELECT from_status, to_status FROM status_changes ORDER BY id")
    return [(r["from_status"], r["to_status"]) for r in rows]


def test_upgrade_keeps_the_two_groups_apart() -> None:
    submitted = _opportunity("Acme", "applying")
    contacted = _opportunity("Globex", "applied")
    _change(contacted, "bookmark", "applying")
    _change(contacted, "applying", "applied")

    command.upgrade(db_migrate._config(), "0014")

    assert _statuses() == {submitted: "applied", contacted: "screening"}
    assert _changes() == [("bookmark", "applied"), ("applied", "screening")]


def test_downgrade_restores_the_old_words() -> None:
    submitted = _opportunity("Acme", "applying")
    contacted = _opportunity("Globex", "applied")
    _change(contacted, "applying", "applied")

    command.upgrade(db_migrate._config(), "0014")
    command.downgrade(db_migrate._config(), "0013")

    assert _statuses() == {submitted: "applying", contacted: "applied"}
    assert _changes() == [("applying", "applied")]


def test_existing_screening_rows_are_refused_not_merged() -> None:
    _opportunity("Initech", "screening")

    with pytest.raises(Exception, match="refusing to merge"):
        command.upgrade(db_migrate._config(), "0014")

    # Nothing half-applied: the refusal runs before either rename.
    with psycopg.connect(TEST_DATABASE_URL) as conn:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == "0013"

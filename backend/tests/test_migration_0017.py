"""Migration 0017 — stored Gmail drafts are deleted (027 S2).

The one way it can do harm is a person's placement: a hand-attached draft
may be the only `assigned` row in its thread, the anchor its siblings are
attached through. These tests step the test database back to 0016, write
rows, and check what comes out.

The fictional cast only (`CLAUDE.md`).
"""

from collections.abc import Iterator

import pytest

from alembic import command
from app import db, db_migrate
from tests.conftest import TEST_DATABASE_URL


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _at_0016() -> Iterator[None]:
    """Each test starts at 0016 with empty tables and leaves the database at head."""
    db_migrate.reset()
    command.downgrade(db_migrate._config(), "0016")
    yield
    db_migrate.reset()


def _opportunity(company: str) -> int:
    co = db.execute("INSERT INTO companies (name) VALUES (%s) RETURNING id", (company,))
    row = db.execute(
        "INSERT INTO opportunities (company_id, status) VALUES (%s, 'applied') RETURNING id",
        (co["id"],),
    )
    return row["id"]


def _email(ext: str, opp: int | None, labels: list[str], status: str, how: str | None) -> None:
    db.execute(
        """
        INSERT INTO emails (opportunity_id, from_addr, labels, source, external_id, thread_id,
                            triage_status, match_method, occurred_at)
        VALUES (%s, 'sam.ortiz@acme.example', %s, 'gmail', %s, 't1', %s, %s, now())
        """,
        (opp, labels, ext, status, how),
    )


def _rows() -> dict[str, tuple]:
    rows = db.query("SELECT external_id, triage_status, match_method FROM emails")
    return {r["external_id"]: (r["triage_status"], r["match_method"]) for r in rows}


def test_drafts_are_deleted_and_sent_mail_kept() -> None:
    acme = _opportunity("Acme")
    _email("draft", acme, ["DRAFT"], "matched", "address")
    _email("sent", acme, ["SENT"], "matched", "address")
    _email("inbound", acme, ["INBOX"], "matched", "address")

    command.upgrade(db_migrate._config(), "0017")

    assert set(_rows()) == {"sent", "inbound"}


def test_a_placed_draft_hands_its_placement_to_the_thread() -> None:
    acme = _opportunity("Acme")
    _email("draft", acme, ["DRAFT"], "assigned", "human")
    _email("sent", acme, ["SENT"], "matched", "thread")

    command.upgrade(db_migrate._config(), "0017")

    assert _rows() == {"sent": ("assigned", "human")}


def test_a_thread_still_placed_by_a_person_is_left_alone() -> None:
    acme = _opportunity("Acme")
    _email("draft", acme, ["DRAFT"], "assigned", "human")
    _email("placed", acme, ["INBOX"], "assigned", "human")
    _email("sent", acme, ["SENT"], "matched", "thread")

    command.upgrade(db_migrate._config(), "0017")

    assert _rows() == {"placed": ("assigned", "human"), "sent": ("matched", "thread")}

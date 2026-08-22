"""Tests for WP1.3 — manual email CRUD (`app.services.emails` + `app.routers.emails`).

Runs against a DEDICATED test database (`job_copilot_test`) so it never
touches the shared `job_copilot` dev DB that other agents/worktrees may be
using concurrently. Every test overrides `DATABASE_URL` + clears the
`get_settings` cache before touching the app, and these fixtures are local to
this module (pytest only autouses fixtures within the file that defines them),
so `test_contracts.py` is unaffected.
"""

import os
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app import db_migrate
from app.config import get_settings
from app.db import execute
from app.enums import Source
from app.main import app
from app.models import EmailCreate, EmailUpdate
from app.services import emails
from tests.conftest import TEST_DATABASE_URL  # single source of truth

client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _schema() -> Iterator[None]:
    """Apply the frozen schema to the dedicated test DB once per test run."""
    prev = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    get_settings.cache_clear()
    db_migrate.reset()  # build the test DB via Alembic migrations (0001 → head)
    yield
    if prev is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = prev
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Point every DB call in this test at the dedicated test DB."""
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    """Truncate everything after each test so tests don't see each other's rows."""
    yield
    execute(
        "TRUNCATE emails, notes, status_changes, contacts, opportunities, companies "
        "RESTART IDENTITY CASCADE"
    )


def _make_opportunity(company: str = "Acme Corp") -> int:
    co = execute(
        "INSERT INTO companies (name) VALUES (%s) "
        "ON CONFLICT (lower(name)) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (company,),
    )
    row = execute("INSERT INTO opportunities (company_id) VALUES (%s) RETURNING id", (co["id"],))
    assert row is not None
    return row["id"]


def _make_contact(opportunity_id: int, name: str = "Jamie Recruiter") -> int:
    row = execute("INSERT INTO contacts (name) VALUES (%s) RETURNING id", (name,))
    assert row is not None
    contact_id = row["id"]
    execute(
        "INSERT INTO opportunity_contacts (opportunity_id, contact_id) VALUES (%s, %s)",
        (opportunity_id, contact_id),
    )
    return contact_id


# ── service layer ───────────────────────────────────────────────────────────


def test_create_email_defaults_to_manual_source() -> None:
    opp_id = _make_opportunity()
    email = emails.create_email(opp_id, EmailCreate(subject="Re: your application"))

    assert email.id is not None
    assert email.opportunity_id == opp_id
    assert email.subject == "Re: your application"
    assert email.source == Source.MANUAL
    assert email.external_id is None
    assert email.created_at is not None


def test_create_email_stores_notes_distinct_from_body() -> None:
    """`notes` is Matt's annotation ABOUT the email, distinct from `body`."""
    opp_id = _make_opportunity()
    email = emails.create_email(
        opp_id,
        EmailCreate(
            from_addr="recruiter@acme.com",
            subject="Interview scheduling",
            body="Hi, are you free Thursday at 2pm?",
            notes="Follow up if no reply by Friday",
        ),
    )
    assert email.body == "Hi, are you free Thursday at 2pm?"
    assert email.notes == "Follow up if no reply by Friday"


def test_get_email_returns_none_for_unknown_id() -> None:
    assert emails.get_email(999_999) is None


def test_get_email_round_trips() -> None:
    opp_id = _make_opportunity()
    created = emails.create_email(opp_id, EmailCreate(subject="Hello"))
    fetched = emails.get_email(created.id)
    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.subject == "Hello"


def test_list_emails_scopes_by_opportunity() -> None:
    opp_a = _make_opportunity("Company A")
    opp_b = _make_opportunity("Company B")
    emails.create_email(opp_a, EmailCreate(subject="A1"))
    emails.create_email(opp_b, EmailCreate(subject="B1"))

    a_emails = emails.list_emails(opp_a)
    assert [e.subject for e in a_emails] == ["A1"]

    b_emails = emails.list_emails(opp_b)
    assert [e.subject for e in b_emails] == ["B1"]


def test_list_emails_unassigned_when_none() -> None:
    opp_id = _make_opportunity()
    emails.create_email(opp_id, EmailCreate(subject="assigned"))
    emails.create_email(None, EmailCreate(subject="unassigned"))

    unassigned = emails.list_emails(None)
    assert [e.subject for e in unassigned] == ["unassigned"]
    assert unassigned[0].opportunity_id is None


def test_list_emails_orders_by_effective_date_desc() -> None:
    """Effective date = COALESCE(occurred_at, created_at); ties break id DESC."""
    opp_id = _make_opportunity()
    older = emails.create_email(
        opp_id,
        EmailCreate(subject="older", occurred_at=datetime(2026, 1, 1, tzinfo=UTC)),
    )
    newer = emails.create_email(
        opp_id,
        EmailCreate(subject="newer", occurred_at=datetime(2026, 6, 1, tzinfo=UTC)),
    )
    # No occurred_at → falls back to created_at, which is "now" (newest of all).
    no_date = emails.create_email(opp_id, EmailCreate(subject="no_date"))

    result = emails.list_emails(opp_id)
    assert [e.id for e in result] == [no_date.id, newer.id, older.id]


# ── partial update semantics (PRD / contract: exclude_unset, not exclude_none) ──


def test_update_email_absent_field_is_left_alone() -> None:
    opp_id = _make_opportunity()
    email = emails.create_email(opp_id, EmailCreate(subject="Original", body="body text"))

    updated = emails.update_email(email.id, EmailUpdate(subject="Updated"))
    assert updated is not None
    assert updated.subject == "Updated"
    assert updated.body == "body text"  # untouched


def test_update_email_explicit_null_clears_field() -> None:
    opp_id = _make_opportunity()
    email = emails.create_email(opp_id, EmailCreate(subject="Original", body="body text"))

    updated = emails.update_email(email.id, EmailUpdate(body=None))
    assert updated is not None
    assert updated.subject == "Original"  # untouched
    assert updated.body is None  # explicitly cleared


def test_update_email_reassigns_opportunity() -> None:
    opp_a = _make_opportunity("Company A")
    opp_b = _make_opportunity("Company B")
    email = emails.create_email(opp_a, EmailCreate(subject="hi"))

    updated = emails.update_email(email.id, EmailUpdate(opportunity_id=opp_b))
    assert updated is not None
    assert updated.opportunity_id == opp_b


def test_update_email_detaches_with_explicit_null_opportunity_id() -> None:
    opp_id = _make_opportunity()
    email = emails.create_email(opp_id, EmailCreate(subject="hi"))

    updated = emails.update_email(email.id, EmailUpdate(opportunity_id=None))
    assert updated is not None
    assert updated.opportunity_id is None
    # Confirm it now shows up in the unassigned list.
    assert email.id in {e.id for e in emails.list_emails(None)}


def test_update_email_sets_contact_id() -> None:
    opp_id = _make_opportunity()
    contact_id = _make_contact(opp_id)
    email = emails.create_email(opp_id, EmailCreate(subject="hi"))

    updated = emails.update_email(email.id, EmailUpdate(contact_id=contact_id))
    assert updated is not None
    assert updated.contact_id == contact_id


def test_update_email_returns_none_for_unknown_id() -> None:
    assert emails.update_email(999_999, EmailUpdate(subject="x")) is None


def test_update_email_no_fields_returns_current_row() -> None:
    opp_id = _make_opportunity()
    email = emails.create_email(opp_id, EmailCreate(subject="hi"))
    updated = emails.update_email(email.id, EmailUpdate())
    assert updated is not None
    assert updated.subject == "hi"


# ── delete ───────────────────────────────────────────────────────────────────


def test_delete_email_returns_true_and_removes_row() -> None:
    opp_id = _make_opportunity()
    email = emails.create_email(opp_id, EmailCreate(subject="bye"))
    assert emails.delete_email(email.id) is True
    assert emails.get_email(email.id) is None


def test_delete_email_returns_false_for_unknown_id() -> None:
    assert emails.delete_email(999_999) is False


# ── router (HTTP layer) ─────────────────────────────────────────────────────


def test_post_email_endpoint_creates_and_returns_201() -> None:
    opp_id = _make_opportunity()
    res = client.post(
        f"/api/opportunities/{opp_id}/emails",
        json={"subject": "Thanks for chatting", "from_addr": "me@example.com"},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["opportunity_id"] == opp_id
    assert body["subject"] == "Thanks for chatting"
    assert body["source"] == "manual"


def test_post_email_endpoint_404_for_unknown_opportunity() -> None:
    res = client.post("/api/opportunities/999999/emails", json={"subject": "x"})
    assert res.status_code == 404


def test_patch_email_endpoint_updates() -> None:
    opp_id = _make_opportunity()
    created = client.post(f"/api/opportunities/{opp_id}/emails", json={"subject": "v1"}).json()

    res = client.patch(f"/api/emails/{created['id']}", json={"subject": "v2"})
    assert res.status_code == 200
    assert res.json()["subject"] == "v2"


def test_patch_email_endpoint_404_for_unknown_id() -> None:
    res = client.patch("/api/emails/999999", json={"subject": "x"})
    assert res.status_code == 404


def test_delete_email_endpoint_removes_row() -> None:
    opp_id = _make_opportunity()
    created = client.post(f"/api/opportunities/{opp_id}/emails", json={"subject": "v1"}).json()

    res = client.delete(f"/api/emails/{created['id']}")
    assert res.status_code == 200
    assert res.json() == {"deleted": True, "id": created["id"]}

    follow_up = client.patch(f"/api/emails/{created['id']}", json={"subject": "x"})
    assert follow_up.status_code == 404


def test_delete_email_endpoint_404_for_unknown_id() -> None:
    res = client.delete("/api/emails/999999")
    assert res.status_code == 404

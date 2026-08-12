"""Tests for WP1.4 — `app.granola_client`, `app.services.granola`, `app.routers.granola`.

Fixture-driven, no network: every test either loads the redacted captures in
`tests/fixtures/granola_*.json` (via `granola_client.load_fixture`) or drives
`app.granola_client`'s HTTP layer through an in-process `httpx.MockTransport`
(SPIKE-1/SPIKE-2 both note the live API is `grn_`-key-gated and *only* the
throwaway spike script hit the network — this suite must not).

Runs against the shared test database (`job_copilot_test`) per
`tests/conftest.py`.
"""

import functools
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db, enums, granola_client, models
from app.config import Settings
from app.main import app
from app.services import granola, notes
from tests.conftest import TEST_DATABASE_URL  # single source of truth

FIXTURE_LIST = granola_client.load_fixture("list")
FIXTURE_GET = granola_client.load_fixture("get")[0]  # "Acme Corp Tracker", calendar_event: null
FIXTURE_GET_MEETING = granola_client.load_fixture("get_meeting")[0]  # has calendar_event

# ── DB isolation (same pattern as tests/test_notes.py) ───────────────────────


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()  # build the test DB via Alembic migrations (0001 → head)


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE opportunities, contacts, notes, emails, status_changes, sync_state "
            "RESTART IDENTITY CASCADE"
        )
    yield


def _doc(external_id: str, title: str, updated_at: str, **overrides) -> dict:
    base = {
        "id": external_id,
        "object": "note",
        "title": title,
        "created_at": "2026-08-01T00:00:00.000Z",
        "updated_at": updated_at,
        "calendar_event": None,
        "attendees": [{"name": "Jane Doe", "email": "jane.doe@example.com"}],
        "transcript": None,
        "summary_text": "some summary",
        "summary_markdown": "# some summary",
    }
    base.update(overrides)
    return base


# ══════════════════════════════════════════════════════════════════════════
# app.granola_client — fixture loading + HTTP layer (MockTransport, no network)
# ══════════════════════════════════════════════════════════════════════════


def test_load_fixture_unwraps_list_envelope() -> None:
    assert isinstance(FIXTURE_LIST, list) and len(FIXTURE_LIST) > 0
    assert all(item["id"].startswith("not_") for item in FIXTURE_LIST)


def test_load_fixture_wraps_single_document() -> None:
    assert FIXTURE_GET["id"] == "not_YwsKCWxTT7On0c"
    assert FIXTURE_GET["calendar_event"] is None  # SPIKE-1 case


def test_is_configured_reflects_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "get_settings", lambda: Settings(granola_api_key="grn_abc"))
    assert granola_client.is_configured() is True

    monkeypatch.setattr(granola_client, "get_settings", lambda: Settings(granola_api_key=""))
    assert granola_client.is_configured() is False


def test_list_documents_raises_when_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "get_settings", lambda: Settings(granola_api_key=""))
    with pytest.raises(granola_client.GranolaNotConfigured):
        granola_client.list_documents()


def test_get_document_raises_when_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "get_settings", lambda: Settings(granola_api_key=""))
    with pytest.raises(granola_client.GranolaNotConfigured):
        granola_client.get_document("not_x")


def test_list_documents_uses_page_size_and_updated_after_and_pages_via_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Drives the corrected contract end-to-end: `page_size`/`updated_after`
    (never `limit`/`per_page`/`since`), cursor round-tripped, and detail lookups
    for every listed id — using the REAL captured fixtures for two of the ten
    listed ids (the rest 404, exercising the "doc gone" skip path)."""
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )

    requests_seen: list[httpx.Request] = []
    detail_by_id = {FIXTURE_GET["id"]: FIXTURE_GET, FIXTURE_GET_MEETING["id"]: FIXTURE_GET_MEETING}

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        path = request.url.path
        if path == "/v1/notes":
            if "cursor" not in request.url.params:
                return httpx.Response(
                    200,
                    json={
                        "notes": [
                            {"id": n["id"], "title": n["title"], "updated_at": n["updated_at"]}
                            for n in FIXTURE_LIST
                        ],
                        "hasMore": True,
                        "cursor": "opaque-page-2-token",
                    },
                )
            return httpx.Response(200, json={"notes": [], "hasMore": False, "cursor": None})
        note_id = path.rsplit("/", 1)[-1]
        doc = detail_by_id.get(note_id)
        if doc is None:
            return httpx.Response(404, json={"error": "not_found", "message": "no such note"})
        return httpx.Response(200, json=doc)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    cursor = datetime(2026, 7, 1, tzinfo=UTC)
    documents = granola_client.list_documents(updated_since=cursor, limit=3)

    # Only the two ids with real fixture detail responses come back; 404s are skipped.
    returned_ids = {d["id"] for d in documents}
    assert returned_ids == {FIXTURE_GET["id"], FIXTURE_GET_MEETING["id"]}

    list_requests = [r for r in requests_seen if r.url.path == "/v1/notes"]
    assert len(list_requests) == 2  # first page + terminating page
    first_page = list_requests[0]
    assert first_page.url.params["page_size"] == "3"
    # millisecond precision (not microsecond) — a live probe found the real API
    # 400s on microsecond-precision `updated_after` values.
    assert first_page.url.params["updated_after"] == "2026-07-01T00:00:00.000Z"
    assert "limit" not in first_page.url.params
    assert "per_page" not in first_page.url.params
    assert "since" not in first_page.url.params

    second_page = list_requests[1]
    assert second_page.url.params["cursor"] == "opaque-page-2-token"


def test_list_documents_clamps_page_size_to_the_live_api_maximum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Beyond the documented SPIKE-2 findings: a live probe during WP1.4 build
    found `page_size` > 30 gets a 400 (`"Number must be less than or equal to
    30"`). `services.granola.sync()` calls `list_documents(limit=100)`, so the
    client must clamp — not just pass the caller's value straight through."""
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )
    seen_page_sizes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_page_sizes.append(request.url.params["page_size"])
        return httpx.Response(200, json={"notes": [], "hasMore": False, "cursor": None})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    granola_client.list_documents(limit=100)

    assert seen_page_sizes == ["30"]


def test_get_document_returns_none_on_404(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not_found"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    assert granola_client.get_document("not_missing") is None


# ══════════════════════════════════════════════════════════════════════════
# app.services.granola — sync() categorization, idempotency, cursor
# ══════════════════════════════════════════════════════════════════════════


def test_sync_no_key_returns_200_shaped_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: False)

    result = granola.sync()

    assert result.skipped_reason is not None
    assert result.items == []
    assert result.fetched == 0
    assert result.new_count == 0


def test_sync_router_returns_200_even_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: False)
    client = TestClient(app)

    resp = client.post("/api/granola/sync")

    assert resp.status_code == 200
    body = resp.json()
    assert body["skipped_reason"] is not None
    assert body["items"] == []


def test_sync_categorizes_new_items_and_persists_sync_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [
        _doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z"),
        _doc("not_b", "Meeting B", "2026-08-02T10:00:00.000Z"),
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    result = granola.sync()

    assert result.fetched == 2
    assert result.new_count == 2
    assert result.update_available_count == 0
    assert result.up_to_date_count == 0
    assert {item.sync_status for item in result.items} == {enums.SyncStatus.NEW}
    assert {item.external_id for item in result.items} == {"not_a", "not_b"}

    inbox = notes.list_inbox()
    assert {i.external_id for i in inbox} == {"not_a", "not_b"}
    assert all(i.sync_status == enums.SyncStatus.NEW for i in inbox)


def test_sync_maps_summary_attendees_and_occurred_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    monkeypatch.setattr(
        granola_client, "list_documents", lambda **kw: [FIXTURE_GET, FIXTURE_GET_MEETING]
    )

    granola.sync()

    inbox = {i.external_id: i for i in notes.list_inbox()}

    hand_typed = inbox[FIXTURE_GET["id"]]
    assert hand_typed.ai_summary == FIXTURE_GET["summary_text"]
    assert hand_typed.transcript is None  # SPIKE-1: never populated
    assert [a.email for a in hand_typed.attendees] == [a["email"] for a in FIXTURE_GET["attendees"]]
    # no calendar_event -> falls back to created_at
    assert hand_typed.occurred_at.isoformat().startswith("2026-08-07T16:10:39")

    meeting = inbox[FIXTURE_GET_MEETING["id"]]
    # calendar_event present -> scheduled_start_time wins (compare the instant;
    # Postgres round-trips TIMESTAMPTZ as UTC regardless of the input offset).
    expected_start = FIXTURE_GET_MEETING["calendar_event"]["scheduled_start_time"]
    assert meeting.occurred_at == datetime.fromisoformat(expected_start)


def test_sync_is_idempotent_no_duplicates_second_run_all_up_to_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    first = granola.sync()
    assert first.new_count == 1

    second = granola.sync()
    assert second.new_count == 0
    assert second.up_to_date_count == 1
    assert second.items[0].sync_status == enums.SyncStatus.UP_TO_DATE

    assert len(notes.list_inbox()) == 1  # no duplicate row


def test_sync_flags_update_available_without_overwriting_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    original = [_doc("not_a", "Original title", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: original)
    granola.sync()

    newer = [_doc("not_a", "Upstream renamed this", "2026-08-05T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: newer)
    result = granola.sync()

    assert result.new_count == 0
    assert result.update_available_count == 1
    assert result.items[0].sync_status == enums.SyncStatus.UPDATE_AVAILABLE

    inbox = notes.list_inbox()
    assert len(inbox) == 1
    assert inbox[0].title == "Original title"  # NOT overwritten (MVP: badge only)
    assert inbox[0].sync_status == enums.SyncStatus.UPDATE_AVAILABLE


def test_sync_never_resurrects_attached_or_dismissed_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    opp = db.execute("INSERT INTO opportunities (company) VALUES ('Acme') RETURNING id")
    assert opp is not None
    opp_id = opp["id"]

    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)
    granola.sync()

    note = notes.list_inbox()[0]
    attach_result = notes.attach_note(note.id, models.NoteAttachRequest(opportunity_id=opp_id))
    assert attach_result is not None

    # Re-sync with a newer upstream timestamp: must not detach, must not
    # reappear in the (unassigned-only) inbox.
    newer = [_doc("not_a", "Meeting A", "2026-08-06T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: newer)
    result = granola.sync()

    assert result.update_available_count == 1
    assert result.items[0].opportunity_id == opp_id
    assert notes.list_inbox() == []  # gone from the inbox (it's attached)

    still_attached = notes.get_note(note.id)
    assert still_attached is not None
    assert still_attached.opportunity_id == opp_id
    assert still_attached.dismissed_at is None


def test_sync_advances_cursor_and_second_run_passes_it_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    assert granola.get_last_synced_at() is None

    seen_updated_since: list[datetime | None] = []

    def fake_list_documents(updated_since: datetime | None = None, limit: int = 100) -> list:
        seen_updated_since.append(updated_since)
        return []

    monkeypatch.setattr(granola_client, "list_documents", fake_list_documents)

    first = granola.sync()
    cursor_after_first = granola.get_last_synced_at()
    assert cursor_after_first is not None
    # first run had no stored cursor -> falls back to the lookback window
    assert seen_updated_since[0] is not None
    assert seen_updated_since[0] < first.ran_at

    granola.sync()
    # second run's cursor is exactly what the first run wrote
    assert seen_updated_since[1] == cursor_after_first


def test_sync_force_full_ignores_stored_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    granola.set_last_synced_at(datetime.now(UTC))

    seen_updated_since: list[datetime | None] = []

    def fake_list_documents(updated_since: datetime | None = None, limit: int = 100) -> list:
        seen_updated_since.append(updated_since)
        return []

    monkeypatch.setattr(granola_client, "list_documents", fake_list_documents)

    granola.sync(force_full=True)

    lookback_floor = datetime.now(UTC) - timedelta(days=31)
    assert seen_updated_since[0] is not None
    assert seen_updated_since[0] > lookback_floor  # used the lookback window, not the stored cursor


# ══════════════════════════════════════════════════════════════════════════
# app.routers.granola — /api/granola/inbox
# ══════════════════════════════════════════════════════════════════════════


def test_inbox_endpoint_reflects_persisted_sync_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)
    granola.sync()

    client = TestClient(app)
    resp = client.get("/api/granola/inbox")

    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["external_id"] == "not_a"
    assert body[0]["sync_status"] == "new"

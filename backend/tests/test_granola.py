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
            "TRUNCATE companies, opportunities, contacts, notes, emails, "
            "status_changes, sync_state RESTART IDENTITY CASCADE"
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


def test_list_documents_retries_on_429_and_honours_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Granola documents 25 req/5s burst / 5 req/s sustained and sends no
    `X-RateLimit-*` headers, so a 429 is the only signal we get. Today's
    sequential sync runs at ~3 req/s and never trips it — this is the insurance
    that has to exist before the N+1 detail loop is ever parallelised."""
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )
    slept: list[float] = []
    monkeypatch.setattr(granola_client.time, "sleep", slept.append)

    responses = [
        httpx.Response(429, headers={"Retry-After": "2"}, json={"error": "rate_limited"}),
        httpx.Response(429, json={"error": "rate_limited"}),  # no header -> backoff
        httpx.Response(200, json={"notes": [], "hasMore": False, "cursor": None}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    assert granola_client.list_documents() == []
    assert slept == [2.0, 2.0]  # Retry-After, then 1.0 * 2**1


def test_list_documents_gives_up_after_max_retries_on_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )
    monkeypatch.setattr(granola_client.time, "sleep", lambda _seconds: None)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, json={"error": "rate_limited"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    with pytest.raises(httpx.HTTPStatusError):
        granola_client.list_documents()
    assert attempts == 4


def test_server_errors_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only 429 is retried — a genuine failure must surface immediately rather
    than stalling the sync for tens of seconds first."""
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(500, json={"error": "boom"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    with pytest.raises(httpx.HTTPStatusError):
        granola_client.list_documents()
    assert attempts == 1


def _segment(text: str, attribution: str = "them") -> dict:
    return {
        "text": text,
        "start_time": "2026-08-12T18:39:42.826Z",
        "end_time": "2026-08-12T18:39:43.906Z",
        "speaker": {"source": "speaker", "attribution": attribution},
    }


def test_get_document_requests_the_transcript_inline(monkeypatch: pytest.MonkeyPatch) -> None:
    """One request, not two: `?include=transcript` embeds the segments."""
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "not_a", "transcript": [_segment("hi")]})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    doc = granola_client.get_document("not_a")

    assert doc is not None and len(doc["transcript"]) == 1
    assert len(seen) == 1  # no follow-up call to /transcript
    assert seen[0].url.params["include"] == "transcript"


def test_get_document_falls_back_to_the_paged_endpoint_on_413(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transcript too large to inline must still arrive COMPLETE.

    The dedicated endpoint caps each page at 50 segments and signals more via
    `hasMore`/`cursor` (live probe 2026-08-15) — reading only the first page
    would silently store a third of the meeting while returning 200.
    """
    monkeypatch.setattr(
        granola_client, "get_settings", lambda: Settings(granola_api_key="grn_testkey")
    )
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/v1/notes/not_big":
            if request.url.params.get("include") == "transcript":
                return httpx.Response(413, json={"code": "TRANSCRIPT_TOO_LARGE"})
            return httpx.Response(200, json={"id": "not_big", "title": "Long call"})
        # dedicated transcript endpoint — two pages
        if "cursor" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "transcript": [_segment(f"page1-{i}") for i in range(50)],
                    "hasMore": True,
                    "cursor": "page-2",
                },
            )
        return httpx.Response(
            200,
            json={"transcript": [_segment("page2-0")], "hasMore": False, "cursor": None},
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", functools.partial(httpx.Client, transport=transport))

    doc = granola_client.get_document("not_big")

    assert doc is not None
    assert len(doc["transcript"]) == 51  # BOTH pages, not just the first 50
    assert doc["title"] == "Long call"
    assert paths.count("/v1/notes/not_big/transcript") == 2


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
    # `summary_markdown` is preferred — same content as `summary_text`, but it
    # keeps the headings and bullets (2026-08-15 re-probe).
    assert hand_typed.ai_summary == FIXTURE_GET["summary_markdown"]
    # These captures predate transcript support and have `transcript: null`.
    assert hand_typed.transcript is None
    assert [a.email for a in hand_typed.attendees] == [a["email"] for a in FIXTURE_GET["attendees"]]
    # no calendar_event -> falls back to created_at
    assert hand_typed.occurred_at.isoformat().startswith("2026-08-07T16:10:39")

    meeting = inbox[FIXTURE_GET_MEETING["id"]]
    # calendar_event present -> scheduled_start_time wins (compare the instant;
    # Postgres round-trips TIMESTAMPTZ as UTC regardless of the input offset).
    expected_start = FIXTURE_GET_MEETING["calendar_event"]["scheduled_start_time"]
    assert meeting.occurred_at == datetime.fromisoformat(expected_start)


def test_sync_maps_private_notes_to_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the human TYPED, which the 2026-08-15 spike recorded as absent.

    The distinction that makes this worth ingesting: `ai_summary` is Granola's
    REWRITE of this text, so a pasted URL or job description survives into the
    summary only if the summariser chose to keep it. Here the URL is in the
    private notes and nowhere in the summary — which is the real shape, not a
    contrived one.
    """
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    typed = "# JD for the Acme role\n\nhttps://jobs.example.com/acme/staff-backend\n\nRemote."
    docs = [
        _doc(
            "not_typed",
            "Acme - JD",
            "2026-09-14T10:00:00.000Z",
            private_notes_markdown=typed,
            private_notes_text="JD for the Acme role ...",
            summary_markdown="# Summary\n\nA backend role.",
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    granola.sync()

    note = notes.list_inbox()[0]
    assert note.body == typed
    # `_markdown` preferred over `_text`, same reason as the summary: the
    # markup is structure the chunker and the UI both use.
    assert note.body != docs[0]["private_notes_text"]
    assert "jobs.example.com" not in (note.ai_summary or "")


def test_sync_falls_back_to_private_notes_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [
        _doc(
            "not_plain",
            "Plain",
            "2026-09-14T10:00:00.000Z",
            private_notes_markdown=None,
            private_notes_text="typed without markup",
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    granola.sync()
    assert notes.list_inbox()[0].body == "typed without markup"


def test_a_resync_refreshes_body_because_the_source_owns_it_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`body` moved into `_EXTERNAL_OWNED_COLUMNS` when the mapper started
    populating it, which is the rule that list documents.

    The consequence is deliberate and worth pinning: a Granola-sourced note's
    body now belongs to Granola, so editing it upstream wins. Human-owned
    columns are still untouchable — asserted here alongside, because that is
    the pair that has to stay true together.
    """
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    first = [_doc("not_a", "v1", "2026-09-01T10:00:00.000Z", private_notes_markdown="first pass")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: first)
    granola.sync()

    opp = db.execute(
        "WITH c AS (INSERT INTO companies (name) VALUES ('Acme') RETURNING id) "
        "INSERT INTO opportunities (company_id) SELECT id FROM c RETURNING id"
    )
    assert opp is not None
    note_id = notes.list_inbox()[0].id
    notes.attach_note(note_id, models.NoteAttachRequest(opportunity_id=opp["id"]))

    second = [
        _doc("not_a", "v2", "2026-09-05T10:00:00.000Z", private_notes_markdown="typed more later")
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: second)
    granola.sync()

    refreshed = notes.get_note(note_id)
    assert refreshed is not None
    assert refreshed.body == "typed more later"
    # the human's column, untouched by the refresh
    assert refreshed.opportunity_id is not None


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


def test_sync_applies_the_update_instead_of_only_badging_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    original = [_doc("not_a", "Original title", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: original)
    granola.sync()

    newer = [
        _doc(
            "not_a",
            "Upstream renamed this",
            "2026-08-05T10:00:00.000Z",
            summary_markdown="upstream rewrote the summary",
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: newer)
    result = granola.sync()

    assert result.new_count == 0
    assert result.update_available_count == 1
    assert result.items[0].sync_status == enums.SyncStatus.UPDATE_AVAILABLE

    inbox = notes.list_inbox()
    assert len(inbox) == 1
    assert inbox[0].title == "Upstream renamed this"  # actually applied now
    assert inbox[0].ai_summary == "upstream rewrote the summary"
    assert inbox[0].sync_status == enums.SyncStatus.UPDATE_AVAILABLE


def test_sync_update_badge_resolves_on_the_next_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sticky-badge bug: the old code never advanced the stored stamp, so
    `fetched > stored` stayed true forever and the badge re-fired every sync
    with no path back to `up_to_date`."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    first = [_doc("not_a", "v1", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: first)
    granola.sync()

    newer = [_doc("not_a", "v2", "2026-08-05T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: newer)
    assert granola.sync().update_available_count == 1

    # Same payload again: nothing upstream moved, so the badge must clear.
    third = granola.sync()
    assert third.update_available_count == 0
    assert third.up_to_date_count == 1
    assert notes.list_inbox()[0].sync_status == enums.SyncStatus.UP_TO_DATE


def test_sync_does_not_touch_updated_at_when_nothing_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The badge write is guarded by `IS DISTINCT FROM`. Without it every row
    takes an UPDATE every sync, the `notes_set_updated_at` trigger fires, and
    `updated_at` stops meaning "when did this note actually change"."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)
    granola.sync()  # inserts, badge 'new'
    granola.sync()  # badge 'new' -> 'up_to_date', one real write

    row = db.query_one("SELECT updated_at FROM notes WHERE external_id = 'not_a'")
    assert row is not None
    settled_at = row["updated_at"]

    granola.sync()  # nothing changed: no content write, no badge write

    row = db.query_one("SELECT updated_at FROM notes WHERE external_id = 'not_a'")
    assert row is not None
    assert row["updated_at"] == settled_at


def test_sync_never_resurrects_attached_or_dismissed_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    opp = db.execute(
        "WITH c AS (INSERT INTO companies (name) VALUES ('Acme') RETURNING id) "
        "INSERT INTO opportunities (company_id) SELECT id FROM c RETURNING id"
    )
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


def _recording_list_documents(
    monkeypatch: pytest.MonkeyPatch, docs: list[dict]
) -> list[datetime | None]:
    """Stub `list_documents` to return `docs`, recording each `updated_since`."""
    seen: list[datetime | None] = []

    def fake_list_documents(updated_since: datetime | None = None, limit: int = 100) -> list:
        seen.append(updated_since)
        return docs

    monkeypatch.setattr(granola_client, "list_documents", fake_list_documents)
    return seen


def test_sync_cursor_comes_from_the_newest_document_not_the_local_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cursor bug: it used to be `datetime.now()` at run start — a local
    wall clock compared against Granola's server-side `updated_at`, so anything
    behind it (clock skew, a mid-run edit, an over-eager seed) was permanently
    unreachable. It must now be derived from the data we actually received."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    newest = datetime(2026, 8, 2, 10, 0, tzinfo=UTC)
    docs = [
        _doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z"),
        _doc("not_b", "Meeting B", "2026-08-02T10:00:00.000Z"),
    ]
    _recording_list_documents(monkeypatch, docs)

    result = granola.sync()

    overlap = timedelta(minutes=Settings().granola_cursor_overlap_minutes)
    assert granola.get_last_synced_at() == newest - overlap
    assert result.cursor_to == newest - overlap
    assert result.cursor_to < result.ran_at  # NOT the run's start time


def test_sync_leaves_the_cursor_untouched_when_nothing_comes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zero-document run is not evidence that we are caught up to *now*."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    stored = datetime(2026, 8, 1, tzinfo=UTC)
    granola.set_last_synced_at(stored)
    _recording_list_documents(monkeypatch, [])

    result = granola.sync()

    assert granola.get_last_synced_at() == stored
    assert result.cursor_to == stored


def test_sync_second_run_passes_the_stored_cursor_back_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    assert granola.get_last_synced_at() is None

    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z")]
    seen = _recording_list_documents(monkeypatch, docs)

    first = granola.sync()
    cursor_after_first = granola.get_last_synced_at()
    assert cursor_after_first is not None
    # first run had no stored cursor -> falls back to the initial lookback window
    assert seen[0] is not None
    assert seen[0] < first.ran_at

    granola.sync()
    assert seen[1] == cursor_after_first


def test_sync_lookback_everything_sends_no_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recovery setting: no `updated_after` bound at all."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    granola.set_last_synced_at(datetime.now(UTC))
    seen = _recording_list_documents(monkeypatch, [])

    result = granola.sync(lookback=enums.SyncLookback.EVERYTHING)

    assert seen == [None]
    assert result.cursor_from is None


@pytest.mark.parametrize(
    ("lookback", "days"),
    [(enums.SyncLookback.DAYS_7, 7), (enums.SyncLookback.DAYS_90, 90)],
)
def test_sync_fixed_lookback_windows_ignore_the_stored_cursor(
    monkeypatch: pytest.MonkeyPatch, lookback: enums.SyncLookback, days: int
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    granola.set_last_synced_at(datetime.now(UTC))  # a cursor that would return nothing
    seen = _recording_list_documents(monkeypatch, [])

    granola.sync(lookback=lookback)

    assert seen[0] is not None
    expected = datetime.now(UTC) - timedelta(days=days)
    assert abs((seen[0] - expected).total_seconds()) < 60


def test_sync_router_accepts_the_lookback_dial(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    seen = _recording_list_documents(monkeypatch, [])
    client = TestClient(app)

    assert client.post("/api/granola/sync?lookback=everything").status_code == 200
    assert client.post("/api/granola/sync").status_code == 200  # defaults to the cursor
    assert client.post("/api/granola/sync?lookback=nonsense").status_code == 422

    assert seen[0] is None  # everything -> unfiltered
    assert seen[1] is not None  # since_last_sync -> initial lookback (no cursor stored)


# ══════════════════════════════════════════════════════════════════════════
# transcripts + summary markdown + force_refresh
# ══════════════════════════════════════════════════════════════════════════


def test_render_transcript_merges_consecutive_turns_and_labels_speakers() -> None:
    rendered = granola.render_transcript(
        [
            _segment("Hey Matt,", "them"),
            _segment("how are you?", "them"),
            _segment("Good thanks.", "me"),
            _segment("Shall we start?", "them"),
        ]
    )

    # Consecutive same-speaker segments collapse into one turn; no timestamps.
    assert rendered == "Them: Hey Matt, how are you?\n\nMe: Good thanks.\n\nThem: Shall we start?"


def test_render_transcript_handles_empty_and_unknown_speakers() -> None:
    assert granola.render_transcript(None) is None
    assert granola.render_transcript([]) is None
    assert granola.render_transcript([_segment("   ", "me")]) is None

    unknown = granola.render_transcript([{"text": "who said this?"}])
    assert unknown == "Unknown: who said this?"


def test_sync_stores_the_transcript_and_prefers_markdown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [
        _doc(
            "not_a",
            "Meeting A",
            "2026-08-01T10:00:00.000Z",
            summary_text="flat summary",
            summary_markdown="# Heading\n\n- bullet",
            transcript=[_segment("Hello.", "them"), _segment("Hi.", "me")],
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    granola.sync()

    note = notes.list_inbox()[0]
    assert note.transcript == "Them: Hello.\n\nMe: Hi."
    # markdown wins: same content as summary_text but keeps the structure
    assert note.ai_summary == "# Heading\n\n- bullet"


def test_force_refresh_backfills_a_field_we_started_ingesting_late(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stamp gate cannot see OUR schema changing.

    A note ingested before transcripts were supported has `transcript = NULL`
    and an unchanged upstream `updated_at`, so a normal re-sync reports
    UP_TO_DATE and writes nothing. `force_refresh` is the only way back.
    """
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    stamp = "2026-08-01T10:00:00.000Z"

    # First ingest: pretend the client didn't ask for transcripts yet.
    without = [_doc("not_a", "Meeting A", stamp, transcript=None)]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: without)
    granola.sync()
    assert notes.list_inbox()[0].transcript is None

    # Same stamp, but now the payload carries a transcript.
    with_transcript = [_doc("not_a", "Meeting A", stamp, transcript=[_segment("Hello.", "them")])]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: with_transcript)

    plain = granola.sync()
    assert plain.up_to_date_count == 1
    assert notes.list_inbox()[0].transcript is None  # gate blocked it, as designed

    forced = granola.sync(force_refresh=True)
    assert forced.update_available_count == 1
    assert notes.list_inbox()[0].transcript == "Them: Hello."


def test_force_refresh_still_never_touches_human_owned_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    opp = db.execute(
        "WITH c AS (INSERT INTO companies (name) VALUES ('Acme') RETURNING id) "
        "INSERT INTO opportunities (company_id) SELECT id FROM c RETURNING id"
    )
    assert opp is not None

    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z")]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)
    granola.sync()

    note = notes.list_inbox()[0]
    notes.attach_note(note.id, models.NoteAttachRequest(opportunity_id=opp["id"]))
    notes.dismiss_note(note.id)

    granola.sync(force_refresh=True)

    after = notes.get_note(note.id)
    assert after is not None
    assert after.opportunity_id == opp["id"]  # still attached
    assert after.dismissed_at is not None  # still dismissed


def _folder(fid: str, name: str, parent: str | None = None) -> dict:
    return {"object": "folder", "id": fid, "name": name, "parent_folder_id": parent}


def test_leaf_folder_ignores_array_position() -> None:
    """The live API returns both orders, so position must not decide.

    spike_findings_granola.md claimed `[leaf, ...ancestors]`; taking [0] would
    have filed three of four sampled notes under "Jobs Active".
    """
    root = _folder("fol_root", "Jobs Active")
    child = _folder("fol_leaf", "Northwind - Nathan", parent="fol_root")

    assert granola.leaf_folder([root, child])["id"] == "fol_leaf"  # leaf last
    assert granola.leaf_folder([child, root])["id"] == "fol_leaf"  # leaf first


def test_leaf_folder_edge_cases() -> None:
    assert granola.leaf_folder(None) is None
    assert granola.leaf_folder([]) is None
    solo = _folder("fol_only", "tbd - Sam Ortiz")
    assert granola.leaf_folder([solo])["id"] == "fol_only"

    # Three levels: only the deepest is the leaf.
    a = _folder("fol_a", "root")
    b = _folder("fol_b", "mid", parent="fol_a")
    c = _folder("fol_c", "leaf", parent="fol_b")
    assert granola.leaf_folder([a, b, c])["id"] == "fol_c"


def test_sync_stores_the_leaf_folder_and_web_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [
        _doc(
            "not_a",
            "Meeting A",
            "2026-08-01T10:00:00.000Z",
            folder_membership=[
                _folder("fol_root", "Jobs Active"),
                _folder("fol_leaf", "Acme - Dana Scully", parent="fol_root"),
            ],
            web_url="https://notes.granola.ai/d/abc-123",
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    granola.sync()

    note = notes.list_inbox()[0]
    assert note.external_folder_id == "fol_leaf"
    assert note.external_folder_name == "Acme - Dana Scully"  # NOT "Jobs Active"
    assert note.web_url == "https://notes.granola.ai/d/abc-123"


def test_sync_follows_a_folder_rename_because_identity_is_the_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rename must refresh the cached name, not orphan the association —
    which is exactly what keying on the name would have done."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    before = [
        _doc(
            "not_a",
            "Meeting A",
            "2026-08-01T10:00:00.000Z",
            folder_membership=[_folder("fol_leaf", "tbd - Sam Ortiz")],
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: before)
    granola.sync()

    after = [
        _doc(
            "not_a",
            "Meeting A",
            "2026-08-05T10:00:00.000Z",
            folder_membership=[_folder("fol_leaf", "Helix Systems - Sam Ortiz")],
        )
    ]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: after)
    granola.sync()

    note = notes.list_inbox()[0]
    assert note.external_folder_id == "fol_leaf"  # identity unchanged
    assert note.external_folder_name == "Helix Systems - Sam Ortiz"  # cache refreshed


def test_sync_handles_a_note_with_no_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Folders are a hint, never a requirement — 2 of 6 sampled had none."""
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    docs = [_doc("not_a", "Meeting A", "2026-08-01T10:00:00.000Z", folder_membership=[])]
    monkeypatch.setattr(granola_client, "list_documents", lambda **kw: docs)

    granola.sync()

    note = notes.list_inbox()[0]
    assert note.external_folder_id is None
    assert note.external_folder_name is None


def test_sync_router_accepts_force_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(granola_client, "is_configured", lambda: True)
    _recording_list_documents(monkeypatch, [])
    client = TestClient(app)

    resp = client.post("/api/granola/sync?lookback=everything&force_refresh=true")

    assert resp.status_code == 200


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

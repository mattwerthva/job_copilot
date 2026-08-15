"""Thin HTTP client for the Granola public API (READ-ONLY).  OWNER: WP1.4.

Signatures are frozen; everything about the *payload* shape is not — SPIKE-1 and
SPIKE-2 (PRD §11) exist precisely to pin down the endpoints, pagination style,
folder representation and the `updated_at` field name. Adjust the private
parsing here after the spikes; keep the public functions as they are so
`services/granola.py` never has to change.

Auth: `Authorization: Bearer <GRANOLA_API_KEY>` (workspace key, prefixed `grn_`).
Base URL: `settings.granola_base_url` (default https://public-api.granola.ai/v1).

There is no write path in this file and there never will be — Granola's public
API is read-only and writing back is an explicit non-goal (PRD §1).

CONTRACT CORRECTION (authorized, see requirements/spike_findings_granola.md):
the frozen docstrings above named the wrong resource/params. The live probe
(SPIKE-1/SPIKE-2) proved:
  * The resource is "notes", not "documents" — `GET /notes` (list),
    `GET /notes/{id}` (detail). `GET /documents` is a 404.
  * Page size query param is `page_size` (NOT `limit`/`per_page` — those are
    silently ignored, default page size 10).
  * Incremental-sync query param is `updated_after=<ISO8601>` (exclusive
    boundary) (NOT `since` — silently ignored).
  * Pagination envelope: `{"notes": [...], "hasMore": <bool>, "cursor": <str|null>}`
    — `cursor` is an opaque token, round-tripped via `?cursor=<token>`.
Re-probed 2026-08-15 (see the banner in spike_findings_granola.md):
  * Transcripts ARE exposed — the spike's `/notes/{id}/transcript` → 404 was
    wrong. `?include=transcript` embeds them inline with no extra request.
  * `/notes/{id}/transcript` pages at 50 segments behind the same
    `{hasMore, cursor}` envelope — ignoring the cursor truncates silently.
Function *names* here are unchanged (frozen); only their internal HTTP calls
were corrected to match the above.
"""

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings

_FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


class GranolaNotConfigured(RuntimeError):
    """Raised when a live call is attempted without a `grn_` key."""


def is_configured() -> bool:
    """True when `settings.granola_api_key` looks like a real workspace key."""
    return get_settings().granola_configured


def _client() -> httpx.Client:
    settings = get_settings()
    base_url = settings.granola_base_url.rstrip("/") + "/"
    return httpx.Client(
        base_url=base_url,
        headers={"Authorization": f"Bearer {settings.granola_api_key}"},
        timeout=30.0,
    )


def _iso(value: datetime) -> str:
    """Format a datetime the way Granola's API expects for `updated_after`.

    Confirmed by a live probe beyond SPIKE-2 (during WP1.4 build): the API
    responds `400 Bad Request` to microsecond-precision timestamps (Python's
    default `.isoformat()` when `microsecond != 0`, e.g. `...531637Z`, 6
    digits) but accepts millisecond precision — exactly the `...015Z` (3
    digits) shape seen on every `updated_at` in the captured fixtures. So we
    always emit exactly 3 fractional digits, truncating (not rounding) the
    microseconds.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    value = value.astimezone(UTC)
    return value.strftime("%Y-%m-%dT%H:%M:%S") + f".{value.microsecond // 1000:03d}Z"


#: Documented limits (docs.granola.ai/introduction): 25 requests / 5s burst,
#: 5 req/s sustained, `429` on exceed, and *no* `X-RateLimit-*` headers — a live
#: probe on 2026-08-13 confirmed none come back. A full sync currently runs at
#: ~3.1 req/s (the N+1 detail loop is sequential), comfortably under the burst
#: budget, so this backoff is insurance rather than a hot path: the moment that
#: loop is parallelised it blows the burst limit immediately.
_MAX_RETRIES = 4
_BACKOFF_BASE_SECONDS = 1.0


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retry `attempt` (0-based), honouring `Retry-After`."""
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            pass  # HTTP-date form — fall through to exponential backoff
    return _BACKOFF_BASE_SECONDS * (2**attempt)


def _get(client: httpx.Client, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
    """`client.get` with exponential backoff on `429 Too Many Requests`.

    Retries only on 429 — every other status (including 5xx) is returned as-is
    for the caller to raise on, so a genuine API failure surfaces immediately
    instead of being retried into a 30s stall. Returns the final response after
    `_MAX_RETRIES` attempts, still 429, and lets `raise_for_status` complain.
    """
    for attempt in range(_MAX_RETRIES):
        response = client.get(url, params=params)
        if response.status_code != 429 or attempt == _MAX_RETRIES - 1:
            return response
        time.sleep(_retry_delay(response, attempt))
    raise AssertionError("unreachable")  # pragma: no cover


#: Live probe found beyond SPIKE-2 (during WP1.4 build): `page_size` above 30
#: 400s with `{"code": "VALIDATION_ERROR", ..., "issue": "Number must be less
#: than or equal to 30"}`. Not in the spike's documented findings (they only
#: tried page_size=3); clamp so callers passing the frozen default (`limit=100`)
#: still get a working request instead of an unconditional 400.
_MAX_PAGE_SIZE = 30


def _list_note_summaries(
    client: httpx.Client, updated_since: datetime | None, page_size: int
) -> list[dict[str, Any]]:
    """Page through `GET /notes`, returning the (thin) list-envelope items.

    The list envelope only carries `id`/`title`/`owner`/`created_at`/`updated_at`
    — no summary/attendees/calendar_event (confirmed live, SPIKE-2). Callers that
    need the full document must follow up with `get_document`.
    """
    params: dict[str, Any] = {"page_size": min(page_size, _MAX_PAGE_SIZE)}
    if updated_since is not None:
        params["updated_after"] = _iso(updated_since)

    items: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        request_params = dict(params)
        if cursor:
            request_params["cursor"] = cursor
        resp = _get(client, "notes", params=request_params)
        resp.raise_for_status()
        data = resp.json()
        items.extend(data.get("notes", []))
        cursor = data.get("cursor")
        if not data.get("hasMore") or not cursor:
            break
    return items


def list_documents(
    updated_since: datetime | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Fetch documents updated since `updated_since`, following pagination.

    Returns the RAW Granola payloads (list of dicts) — mapping to `NoteCreate`
    is the service's job, so the fixture files and the live API can share one
    code path. Raises `GranolaNotConfigured` when no key is present.

    Implementation note (SPIKE-2 correction): `GET /notes` (the list endpoint)
    only returns thin summaries (no `summary_text`/`attendees`/`calendar_event`),
    so this function pages through the list, then fetches the full document
    (`GET /notes/{id}`) for every id, and returns the FULL documents — that is
    what `services/granola.py` needs to map to `NoteCreate`. `limit` is the
    HTTP `page_size` per list request; pagination continues until Granola
    reports `hasMore: false`, regardless of `limit`.
    """
    if not is_configured():
        raise GranolaNotConfigured("GRANOLA_API_KEY is not configured")

    with _client() as client:
        summaries = _list_note_summaries(client, updated_since, limit)
        documents: list[dict[str, Any]] = []
        for summary in summaries:
            doc = _get_document(client, summary["id"])
            if doc is not None:
                documents.append(doc)
        return documents


def _get_transcript_segments(client: httpx.Client, document_id: str) -> list[dict[str, Any]]:
    """Page `GET /notes/{id}/transcript` to completion.

    Live probe 2026-08-15: this endpoint caps each page at **50 segments** and
    reports more via the same `{hasMore, cursor}` envelope as `GET /notes`.
    Reading only the first page silently truncates a long meeting to its first
    few minutes while still returning 200 — so the cursor must be followed.
    """
    segments: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        params = {"cursor": cursor} if cursor else None
        resp = _get(client, f"notes/{document_id}/transcript", params=params)
        if resp.status_code == 404:
            break
        resp.raise_for_status()
        data = resp.json()
        segments.extend(data.get("transcript") or [])
        cursor = data.get("cursor")
        if not data.get("hasMore") or not cursor:
            break
    return segments


def _get_document(client: httpx.Client, document_id: str) -> dict[str, Any] | None:
    """One full document, with its transcript segments under `transcript`.

    `?include=transcript` embeds the whole transcript in the same response — no
    second request, no paging (verified live 2026-08-15 against notes with 94
    and 185 segments). Granola's docs say very large transcripts answer
    `413 TRANSCRIPT_TOO_LARGE`; in that case fetch the document plain and page
    the dedicated endpoint instead.
    """
    resp = _get(client, f"notes/{document_id}", params={"include": "transcript"})
    if resp.status_code == 404:
        return None

    if resp.status_code == 413:
        plain = _get(client, f"notes/{document_id}")
        if plain.status_code == 404:
            return None
        plain.raise_for_status()
        doc = plain.json()
        doc["transcript"] = _get_transcript_segments(client, document_id)
        return doc

    resp.raise_for_status()
    return resp.json()


def get_document(document_id: str) -> dict[str, Any] | None:
    """Fetch one document by Granola id, or None if it is gone."""
    if not is_configured():
        raise GranolaNotConfigured("GRANOLA_API_KEY is not configured")
    with _client() as client:
        return _get_document(client, document_id)


def load_fixture(name: str = "documents") -> list[dict[str, Any]]:
    """Load a recorded response from `backend/tests/fixtures/granola_<name>.json`.

    Tests and the no-key path use this so the build never depends on network
    access (WP1.4 acceptance criteria).

    Path note: the captured SPIKE fixtures live flat under `tests/fixtures/` as
    `granola_list.json` / `granola_get.json` / `granola_get_meeting.json` /
    `granola_folders.json` (not a `fixtures/granola/` subdirectory as the
    original docstring here assumed) — this loads from the real location.
    List/folder envelopes (`{"notes": [...]}` / `{"folders": [...]}`) are
    unwrapped to their inner list; a single-document fixture is wrapped in a
    one-item list, so callers always get `list[dict]`.
    """
    path = _FIXTURES_DIR / f"granola_{name}.json"
    data = json.loads(path.read_text())
    if isinstance(data, dict):
        if "notes" in data:
            return data["notes"]
        if "folders" in data:
            return data["folders"]
        return [data]
    return data

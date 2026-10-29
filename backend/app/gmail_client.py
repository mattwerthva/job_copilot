"""A read-only Gmail REST client: list message ids, read metadata.  OWNER: ingest I2/I3.

Plain `httpx` with a bearer token from `google_auth`, the same way the Granola
client is plain HTTP: the API is the primitive, and two endpoints do not need
an SDK.

    GET /users/me/messages?q=…            ids and thread ids, 500 a page
    GET /users/me/messages/{id}?format=metadata&metadataHeaders=…
                                          headers, labels, snippet — no body
    GET /users/me/threads/{id}?format=metadata&metadataHeaders=…
                                          the same, for every message in a thread
    GET /users/me/messages/{id}?format=full
                                          the body — only for a message already
                                          attached to an opportunity (I3)

`format=metadata` is the point for I2 and for I3's thin records: the body is
not in the response at all, so it cannot be stored by accident.
"""

import time
from collections.abc import Iterator

import httpx

from app import google_auth
from app.config import Settings, get_settings

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

#: The headers matching and threading need. A reply needs Message-ID and
#: References to thread (plan §5), so they are read from the start.
#: List-Unsubscribe / List-Id mark bulk mail, which the company-name rule
#: does not trust (mail_rules.match).
METADATA_HEADERS = (
    "From",
    "To",
    "Cc",
    "Subject",
    "Date",
    "Message-ID",
    "References",
    "List-Unsubscribe",
    "List-Id",
)

#: Gmail answers 429 when a user's quota is exceeded, and occasionally 5xx.
#: It ALSO answers 403 for its per-minute quota ("Units per minute per user"),
#: with reason `rateLimitExceeded`, which looks like a permissions error and is
#: not one. Measured on the first dry run: 403 after about 250 metadata reads
#: at 8 threads. All of these are retried with backoff up to a minute, long
#: enough for the per-minute window to reset; any other 403 is raised.
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
_RETRIES = 7
_MAX_BACKOFF_SECONDS = 64


def _is_rate_limit(response: httpx.Response) -> bool:
    if response.status_code in _RETRY_STATUSES:
        return True
    if response.status_code != 403:
        return False
    try:
        errors = response.json().get("error", {}).get("errors", [])
    except ValueError:
        return False
    return any(e.get("reason") in _RATE_LIMIT_REASONS for e in errors)


class Gmail:
    def __init__(
        self, settings: Settings | None = None, *, http_client: httpx.Client | None = None
    ):
        self._settings = settings or get_settings()
        self._http = http_client or httpx.Client(timeout=30)
        self._token: str | None = None

    def _get(self, path: str, params: list[tuple[str, str]] | dict) -> dict:
        refreshed = False
        for attempt in range(_RETRIES + 1):
            if self._token is None:
                self._token = google_auth.access_token(self._settings, http_client=self._http)
            response = self._http.get(
                f"{BASE}{path}", params=params, headers={"Authorization": f"Bearer {self._token}"}
            )
            if response.status_code == 401 and not refreshed:
                # Expired between handing out and use: drop it and fetch again,
                # once. A second 401 is a real refusal.
                self._token, refreshed = None, True
                continue
            if attempt < _RETRIES and _is_rate_limit(response):
                time.sleep(min(2**attempt, _MAX_BACKOFF_SECONDS))
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError("unreachable")  # the loop always returns or raises

    def message_ids(self, q: str) -> Iterator[tuple[str, str]]:
        """(message id, thread id) for every message matching `q`."""
        page: str | None = None
        while True:
            params = {"q": q, "maxResults": "500"}
            if page:
                params["pageToken"] = page
            body = self._get("/messages", params)
            for m in body.get("messages", []):
                yield m["id"], m["threadId"]
            page = body.get("nextPageToken")
            if not page:
                return

    def metadata(self, message_id: str) -> dict:
        params = [("format", "metadata")] + [("metadataHeaders", h) for h in METADATA_HEADERS]
        return self._get(f"/messages/{message_id}", params)

    def thread(self, thread_id: str) -> list[dict]:
        """Every message in a thread, as `metadata` returns each one."""
        params = [("format", "metadata")] + [("metadataHeaders", h) for h in METADATA_HEADERS]
        return self._get(f"/threads/{thread_id}", params).get("messages", [])

    def full(self, message_id: str) -> dict:
        """The whole message, body included. The sync never calls this: only
        `fetch_email_body`, for a message a rule or a person attached."""
        return self._get(f"/messages/{message_id}", {"format": "full"})

    def profile(self) -> dict:
        return self._get("/profile", {})

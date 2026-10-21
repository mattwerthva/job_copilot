"""Google OAuth for a local app: read-only Gmail and Calendar.  OWNER: ingest I1.

    uv run python -m app.google_auth login    # once: browser consent, stores a refresh token
    uv run python -m app.google_auth whoami   # reads the profile, and nothing else

Plan: `requirements/email_calendar_plan.md` D1.

── the flow, and why it is written out here ─────────────────────────────────
This is OAuth 2.0 for a native app (RFC 8252), the same redirect flow every
"Sign in with Google" button runs:

  1. Start a one-shot HTTP server on 127.0.0.1, on a port the OS picks.
  2. Open the browser at Google's consent page. The URL carries our client id,
     the scopes, `redirect_uri` = that local server, a random `state`, and a
     PKCE `code_challenge`.
  3. The person signs in and allows. Google redirects the browser to the local
     server with `?code=…&state=…`.
  4. Check `state` (it proves the redirect answers OUR request), then POST the
     code to the token endpoint with the PKCE `code_verifier`. Back come an
     access token (about an hour) and a refresh token (long-lived).
  5. Store them. From then on, `access_token()` only ever refreshes.

PKCE (RFC 7636) is what makes this safe for an app whose "client secret" sits
in a file on disk, which for a desktop client Google does not treat as secret.
A code intercepted on its way to the local server is useless without the
verifier, which never left this process.

Google's own library (`google-auth-oauthlib`) does all of this. It is not used
because its `cryptography` dependency does not build on this machine's
toolchain, and the protocol is small enough to read in one file.

── authority is the credential ─────────────────────────────────────────────
`SCOPES` is read-only by construction: this token cannot send, delete or
label mail, or touch the calendar, whatever code holds it. A send-capable
token, when it comes, is a second token used by one endpoint (plan §5).

── the 7-day question ──────────────────────────────────────────────────────
A Cloud project in "Testing" status issues refresh tokens that expire after
seven days. Refresh then fails with `invalid_grant`, which surfaces here as
`GoogleAuthExpired`, never as "no new mail". The token file records
`obtained_at` so that age is visible in `whoami`.
"""

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from app.config import Settings, get_settings

SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
)

#: Refresh this long before Google's stated expiry, so a token never expires
#: between being handed out and being used.
_EXPIRY_MARGIN_SECONDS = 60

#: How long `login` waits for the person to finish in the browser.
LOGIN_TIMEOUT_SECONDS = 300


class GoogleAuthMissing(RuntimeError):
    """No client file or no token yet. The message says which command fixes it."""


class GoogleAuthExpired(RuntimeError):
    """Google refused the refresh token. Re-consent is the only fix."""


class GoogleAuthFailed(RuntimeError):
    """The consent flow did not end with a usable token."""


@dataclass(frozen=True)
class Client:
    """The `installed` block of the client file from the Cloud console."""

    client_id: str
    client_secret: str
    auth_uri: str
    token_uri: str


def load_client(path: str | Path) -> Client:
    path = Path(path)
    if not path.exists():
        raise GoogleAuthMissing(
            f"no OAuth client file at {path}; create a Desktop-app OAuth client in the "
            "Google Cloud console and save its JSON there (README, Google setup)"
        )
    data = json.loads(path.read_text())
    if "installed" not in data:
        raise GoogleAuthMissing(
            f"{path} is not a Desktop-app client (no 'installed' block); "
            "create the OAuth client with application type 'Desktop app'"
        )
    block = data["installed"]
    return Client(block["client_id"], block["client_secret"], block["auth_uri"], block["token_uri"])


# ── the consent flow ──────────────────────────────────────────────────────────


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge). The challenge goes to the browser; the
    verifier stays in this process until the code is exchanged."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorization_url(client: Client, redirect_uri: str, state: str, challenge: str) -> str:
    params = {
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        # A refresh token is only issued for offline access, and only on a
        # fresh consent: `prompt=consent` makes a re-login always get one.
        "access_type": "offline",
        "prompt": "consent",
    }
    return f"{client.auth_uri}?{urlencode(params)}"


def _wait_for_redirect(server: HTTPServer, timeout: float) -> dict[str, str]:
    """Serve requests until one arrives at `/` with a code or an error.
    Anything else (a favicon fetch) gets a 404 and is ignored."""
    received: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 — the stdlib's name
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path != "/" or not ({"code", "error"} & query.keys()):
                self.send_response(404)
                self.end_headers()
                return
            received.update(query)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if "error" in query:
                message = "sign-in was not completed."
            else:
                message = "signed in. You can close this tab."
            self.wfile.write(f"<p>job_copilot: {message}</p>".encode())

        def log_message(self, *args) -> None:  # the query holds the code; keep it off stderr
            pass

    server.RequestHandlerClass = Handler
    deadline = time.monotonic() + timeout
    while not received:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GoogleAuthFailed(f"no answer from the browser within {int(timeout)}s")
        server.timeout = remaining
        server.handle_request()
    return received


def login(
    settings: Settings | None = None,
    *,
    open_browser: Callable[[str], object] = webbrowser.open,
    http_client: httpx.Client | None = None,
    timeout: float = LOGIN_TIMEOUT_SECONDS,
) -> dict:
    """Run the consent flow once and store the token. Returns what was stored."""
    settings = settings or get_settings()
    client = load_client(settings.google_client_secret_path)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)

    # Loopback only, never 0.0.0.0: nothing off this machine can reach it.
    server = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/"
        url = authorization_url(client, redirect_uri, state, challenge)
        print(f"Opening the browser for Google sign-in. If it does not open, visit:\n{url}\n")
        open_browser(url)
        answer = _wait_for_redirect(server, timeout)
    finally:
        server.server_close()

    if answer.get("state") != state:
        raise GoogleAuthFailed("the redirect's state does not match this request; nothing stored")
    if "error" in answer:
        raise GoogleAuthFailed(f"Google returned {answer['error']!r}; nothing stored")

    response = _post(
        http_client,
        client.token_uri,
        {
            "grant_type": "authorization_code",
            "code": answer["code"],
            "redirect_uri": redirect_uri,
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "code_verifier": verifier,
        },
    )
    if response.status_code != 200:
        raise GoogleAuthFailed(f"token exchange failed: {_error_of(response)}")
    body = response.json()
    if "refresh_token" not in body:
        raise GoogleAuthFailed("Google issued no refresh token; nothing stored")

    # Google's consent screen lets the person untick a scope. A token missing
    # one would fail later, mid-sync, for a reason that is far from here.
    granted = set(body.get("scope", "").split())
    missing = [s for s in SCOPES if s not in granted]
    if missing:
        raise GoogleAuthFailed(
            "consent did not grant " + ", ".join(missing) + "; run login again and allow both"
        )

    now = time.time()
    token = {
        "refresh_token": body["refresh_token"],
        "access_token": body["access_token"],
        "expires_at": now + int(body.get("expires_in", 0)),
        "scope": body.get("scope", ""),
        "obtained_at": datetime.fromtimestamp(now, UTC).isoformat(),
    }
    _save_token(settings.google_token_path, token)
    return token


# ── using the token ───────────────────────────────────────────────────────────


def access_token(
    settings: Settings | None = None, *, http_client: httpx.Client | None = None
) -> str:
    """A currently valid access token, refreshed and re-stored if needed."""
    settings = settings or get_settings()
    token = load_token(settings.google_token_path)
    if token["expires_at"] - _EXPIRY_MARGIN_SECONDS > time.time():
        return token["access_token"]

    client = load_client(settings.google_client_secret_path)
    response = _post(
        http_client,
        client.token_uri,
        {
            "grant_type": "refresh_token",
            "refresh_token": token["refresh_token"],
            "client_id": client.client_id,
            "client_secret": client.client_secret,
        },
    )
    if response.status_code == 400 and _error_of(response) == "invalid_grant":
        raise GoogleAuthExpired(
            f"Google refused the refresh token obtained {token.get('obtained_at', '?')}; "
            "run `make google-auth` again. A project in Testing status expires them "
            "after 7 days."
        )
    if response.status_code != 200:
        raise GoogleAuthFailed(f"token refresh failed: {_error_of(response)}")
    body = response.json()
    token["access_token"] = body["access_token"]
    token["expires_at"] = time.time() + int(body.get("expires_in", 0))
    # Google normally keeps the refresh token; if it rotates one, keep the new one.
    token["refresh_token"] = body.get("refresh_token", token["refresh_token"])
    _save_token(settings.google_token_path, token)
    return token["access_token"]


def load_token(path: str | Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise GoogleAuthMissing(f"no Google token at {path}; run `make google-auth`")
    return json.loads(path.read_text())


def _save_token(path: str | Path, token: dict) -> None:
    """Owner-only from the first byte: created 0600, written, then renamed into
    place, so a reader never sees a half-written or world-readable token."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(token, f, indent=2)
    os.replace(tmp, path)


def _post(http_client: httpx.Client | None, url: str, data: dict) -> httpx.Response:
    if http_client is not None:
        return http_client.post(url, data=data)
    with httpx.Client(timeout=30) as owned:
        return owned.post(url, data=data)


def _error_of(response: httpx.Response) -> str:
    try:
        return response.json().get("error", f"HTTP {response.status_code}")
    except ValueError:
        return f"HTTP {response.status_code}"


# ── whoami ────────────────────────────────────────────────────────────────────

GMAIL_PROFILE = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
CALENDAR_PRIMARY = "https://www.googleapis.com/calendar/v3/calendars/primary"


def whoami(settings: Settings | None = None, *, http_client: httpx.Client | None = None) -> dict:
    """One read from each API: proves the token works for both scopes and
    touches no message or event."""
    settings = settings or get_settings()
    headers = {"Authorization": f"Bearer {access_token(settings, http_client=http_client)}"}
    owned = http_client is None
    client = http_client or httpx.Client(timeout=30)
    try:
        profile = client.get(GMAIL_PROFILE, headers=headers)
        profile.raise_for_status()
        calendar = client.get(CALENDAR_PRIMARY, headers=headers)
        calendar.raise_for_status()
    finally:
        if owned:
            client.close()
    p, c = profile.json(), calendar.json()
    return {
        "email": p.get("emailAddress"),
        "messages_total": p.get("messagesTotal"),
        "history_id": p.get("historyId"),
        "calendar_time_zone": c.get("timeZone"),
        "token_obtained_at": load_token(settings.google_token_path).get("obtained_at"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Google sign-in for Gmail and Calendar (read-only)."
    )
    parser.add_argument("command", choices=["login", "whoami"])
    args = parser.parse_args(argv)
    try:
        if args.command == "login":
            token = login()
            print(f"Signed in. Token stored; scopes: {token['scope']}")
        else:
            for key, value in whoami().items():
                print(f"{key:20} {value}")
    except (GoogleAuthMissing, GoogleAuthExpired, GoogleAuthFailed) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

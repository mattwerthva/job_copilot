"""Google OAuth (ingest I1) — the consent flow and the refresh path.

No network. The "browser" is a thread that requests the local redirect server
the way Google's redirect would; Google's token endpoint is an
`httpx.MockTransport`. What must hold: PKCE and state are checked; the token
is read-only and stored owner-only; a refused refresh says to re-consent
rather than looking like an empty mailbox.
"""

import base64
import hashlib
import json
import stat
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest

from app import google_auth
from app.config import Settings

TOKEN_URI = "https://oauth2.example/token"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    client = tmp_path / "client_secret.json"
    client.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "cid.apps.example",
                    "client_secret": "not-really-secret",
                    "auth_uri": "https://accounts.example/o/oauth2/auth",
                    "token_uri": TOKEN_URI,
                }
            }
        )
    )
    return Settings(
        google_client_secret_path=str(client), google_token_path=str(tmp_path / "token.json")
    )


def _token_endpoint(seen: list[dict], reply: httpx.Response) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == TOKEN_URI
        seen.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return reply

    return httpx.Client(transport=httpx.MockTransport(handler))


def _granted(scope: str = " ".join(google_auth.SCOPES)) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": "ya29.access",
            "refresh_token": "1//refresh",
            "expires_in": 3599,
            "scope": scope,
            "token_type": "Bearer",
        },
    )


def _browser(seen_url: list[str], *, state: str | None = None, extra: dict | None = None):
    """Plays the person and Google: reads the consent URL, then requests the
    redirect URI with a code, from another thread (the server blocks this one)."""

    def open_browser(url: str) -> None:
        seen_url.append(url)
        query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        params = {"state": state or query["state"], **(extra or {"code": "4/the-code"})}

        def hit() -> None:
            time.sleep(0.05)
            httpx.get(query["redirect_uri"] + "favicon.ico")  # ignored, as a browser's is
            httpx.get(query["redirect_uri"] + "?" + urlencode(params))

        threading.Thread(target=hit, daemon=True).start()

    return open_browser


def test_pkce_challenge_is_the_s256_of_the_verifier() -> None:
    verifier, challenge = google_auth.pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge == expected.decode() and 43 <= len(verifier) <= 128


def test_login_exchanges_the_code_with_the_verifier_and_stores_owner_only(
    settings: Settings,
) -> None:
    urls: list[str] = []
    posted: list[dict] = []
    token = google_auth.login(
        settings,
        open_browser=_browser(urls),
        http_client=_token_endpoint(posted, _granted()),
        timeout=5,
    )

    consent = {k: v[0] for k, v in parse_qs(urlparse(urls[0]).query).items()}
    assert consent["scope"].split() == list(google_auth.SCOPES)
    assert consent["code_challenge_method"] == "S256" and consent["access_type"] == "offline"
    assert consent["redirect_uri"].startswith("http://127.0.0.1:")

    [exchange] = posted
    assert exchange["grant_type"] == "authorization_code" and exchange["code"] == "4/the-code"
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(exchange["code_verifier"].encode()).digest()
    ).rstrip(b"=")
    assert challenge.decode() == consent["code_challenge"], "the verifier matches the challenge"
    assert exchange["redirect_uri"] == consent["redirect_uri"]

    path = Path(settings.google_token_path)
    assert json.loads(path.read_text())["refresh_token"] == "1//refresh" == token["refresh_token"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_redirect_with_another_state_is_refused(settings: Settings) -> None:
    posted: list[dict] = []
    with pytest.raises(google_auth.GoogleAuthFailed, match="state"):
        google_auth.login(
            settings,
            open_browser=_browser([], state="forged"),
            http_client=_token_endpoint(posted, _granted()),
            timeout=5,
        )
    assert posted == [], "the code is never exchanged"
    assert not Path(settings.google_token_path).exists()


def test_denied_consent_stores_nothing(settings: Settings) -> None:
    with pytest.raises(google_auth.GoogleAuthFailed, match="access_denied"):
        google_auth.login(
            settings,
            open_browser=_browser([], extra={"error": "access_denied"}),
            http_client=_token_endpoint([], _granted()),
            timeout=5,
        )
    assert not Path(settings.google_token_path).exists()


def test_an_unticked_scope_is_caught_at_login(settings: Settings) -> None:
    with pytest.raises(google_auth.GoogleAuthFailed, match="calendar.readonly"):
        google_auth.login(
            settings,
            open_browser=_browser([]),
            http_client=_token_endpoint([], _granted(google_auth.SCOPES[0])),
            timeout=5,
        )


def test_scopes_are_read_only() -> None:
    assert all(scope.endswith(".readonly") for scope in google_auth.SCOPES)


# ── refresh ───────────────────────────────────────────────────────────────────


def _store(settings: Settings, *, expires_in: float) -> None:
    google_auth._save_token(
        settings.google_token_path,
        {
            "refresh_token": "1//refresh",
            "access_token": "old",
            "expires_at": time.time() + expires_in,
            "scope": " ".join(google_auth.SCOPES),
            "obtained_at": "2026-10-21T00:00:00+00:00",
        },
    )


def test_a_valid_token_is_used_without_a_call(settings: Settings) -> None:
    _store(settings, expires_in=3000)
    posted: list[dict] = []
    assert (
        google_auth.access_token(settings, http_client=_token_endpoint(posted, _granted())) == "old"
    )
    assert posted == []


def test_an_expiring_token_is_refreshed_and_stored(settings: Settings) -> None:
    _store(settings, expires_in=30)  # inside the margin
    posted: list[dict] = []
    reply = httpx.Response(200, json={"access_token": "new", "expires_in": 3599})
    assert google_auth.access_token(settings, http_client=_token_endpoint(posted, reply)) == "new"
    assert posted[0]["grant_type"] == "refresh_token"
    stored = google_auth.load_token(settings.google_token_path)
    assert stored["access_token"] == "new" and stored["refresh_token"] == "1//refresh"


def test_a_refused_refresh_says_to_sign_in_again(settings: Settings) -> None:
    _store(settings, expires_in=-1)
    reply = httpx.Response(400, json={"error": "invalid_grant"})
    with pytest.raises(google_auth.GoogleAuthExpired, match="make google-auth"):
        google_auth.access_token(settings, http_client=_token_endpoint([], reply))


def test_missing_files_name_the_fix(settings: Settings, tmp_path: Path) -> None:
    with pytest.raises(google_auth.GoogleAuthMissing, match="make google-auth"):
        google_auth.access_token(settings)
    with pytest.raises(google_auth.GoogleAuthMissing, match="Desktop-app"):
        google_auth.load_client(tmp_path / "absent.json")

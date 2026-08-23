"""Job-description ingest: fetch, extract, blurb, and the URL-in-blurb repair.

Never hits the network. The fetch path is exercised through a stubbed
`httpx.Client`, the same rule the Granola tests follow — a test that depends on
a live job board is a test that fails for reasons that have nothing to do with
this code.
"""

import os

from tests.conftest import TEST_DATABASE_URL

os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db_migrate  # noqa: E402
from app.db import get_conn  # noqa: E402
from app.jdtext import blurb_from_text, html_to_text, looks_like_url  # noqa: E402
from app.main import app  # noqa: E402
from app.models import OpportunityCreate, OpportunityUpdate  # noqa: E402
from app.services import jd as jd_service  # noqa: E402
from app.services import opportunities as svc  # noqa: E402

client = TestClient(app)

_TABLES = (
    "status_changes",
    "notes",
    "opportunity_contacts",
    "contacts",
    "opportunities",
    "companies",
)


@pytest.fixture(scope="session", autouse=True)
def _test_db() -> None:
    db_migrate.reset()


@pytest.fixture(autouse=True)
def _clean_tables():
    with get_conn() as conn:
        conn.execute(f"TRUNCATE TABLE {', '.join(_TABLES)} RESTART IDENTITY CASCADE")
    yield


# ── html_to_text ─────────────────────────────────────────────────────────────


def test_html_to_text_drops_script_and_style_content():
    """Script bodies are the single biggest source of junk in a naive strip —
    a JS-rendered board can carry more code than prose."""
    html = "<html><head><style>.a{color:red}</style></head><body><p>Real prose.</p>"
    html += "<script>var jobs = 'not prose';</script></body></html>"

    text = html_to_text(html)

    assert "Real prose." in text
    assert "color:red" not in text
    assert "not prose" not in text


def test_html_to_text_keeps_block_structure_as_lines():
    html = "<div><h2>Responsibilities</h2><ul><li>Own the platform</li><li>Ship</li></ul></div>"

    text = html_to_text(html)

    assert "Responsibilities" in text
    assert "Own the platform" in text
    # Separate blocks must not run together into one unreadable line.
    assert "ResponsibilitiesOwn" not in text.replace(" ", "")


def test_html_to_text_collapses_whitespace():
    text = html_to_text("<p>a</p>\n\n\n\n<p>b</p>")
    assert "\n\n\n" not in text


# ── blurb_from_text ──────────────────────────────────────────────────────────


def test_blurb_takes_the_first_real_paragraph_not_the_heading():
    text = "# Staff Backend Engineer\n\nWe are building the ingestion platform.\n\nMore later."

    assert blurb_from_text(text) == "We are building the ingestion platform."


def test_blurb_truncates_at_a_word_boundary():
    blurb = blurb_from_text("word " * 200, limit=40)

    assert blurb is not None
    assert len(blurb) <= 40
    assert blurb.endswith("…")
    assert not blurb.rstrip("…").endswith("wor")  # never mid-word


def test_blurb_prefers_a_substantial_paragraph_over_nav_labels():
    """Measured against a real LinkedIn fetch, whose first blocks are chrome:
    "Skip to main content", the page title, "Expand search"."""
    text = "Skip to main content\n\nExpand search\n\nWe own the ingestion platform end to end."

    assert blurb_from_text(text) == "We own the ingestion platform end to end."


def test_blurb_falls_back_when_every_paragraph_is_short():
    """A hand-pasted JD may genuinely be one terse line. A preference for long blocks
    must not become a rule that returns nothing."""
    assert blurb_from_text("Backend role, remote.") == "Backend role, remote."


def test_blurb_of_nothing_is_none():
    assert blurb_from_text(None) is None
    assert blurb_from_text("   \n\n  ") is None


def test_looks_like_url_is_whole_string_only():
    assert looks_like_url("https://example.com/jobs/1")
    assert looks_like_url("  http://example.com  ")
    # A blurb that MENTIONS a link is still a blurb — only a bare URL is misfiled.
    assert not looks_like_url("Great role, see https://example.com")
    assert not looks_like_url(None)


# ── fetch: failure is data, not an exception ─────────────────────────────────


class _FakeResponse:
    def __init__(self, status_code=200, text="", content_type="text/html"):
        self.status_code = status_code
        self.text = text
        self.content = text.encode()
        self.headers = {"content-type": content_type}


class _FakeClient:
    """Stands in for httpx.Client as a context manager."""

    def __init__(self, response=None, raise_exc=None):
        self._response = response
        self._raise = raise_exc

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        if self._raise is not None:
            raise self._raise
        return self._response


def _stub_httpx(monkeypatch, *, response=None, raise_exc=None):
    monkeypatch.setattr(jd_service.httpx, "Client", lambda **kw: _FakeClient(response, raise_exc))


def test_fetch_returns_text_for_a_real_page(monkeypatch):
    body = "<html><body><p>" + ("We need a backend engineer. " * 40) + "</p></body></html>"
    _stub_httpx(monkeypatch, response=_FakeResponse(text=body))

    result = jd_service.fetch_jd_text("https://boards.example/jobs/1")

    assert result.ok
    assert "backend engineer" in (result.text or "")
    assert result.chars > 400
    assert result.blurb  # a placeholder blurb rides along


def test_fetch_warns_when_the_page_looks_like_a_sign_in_wall(monkeypatch):
    """The real LinkedIn URL in this pipeline returns 19k characters of chrome
    with the description buried inside. A warning, not a rejection: the text is
    often still usable, and the human is already looking at the preview."""
    body = "<html><body><p>Sign in to view. Join now to see the role. " + ("x " * 300)
    body += "</p></body></html>"
    _stub_httpx(monkeypatch, response=_FakeResponse(text=body))

    result = jd_service.fetch_jd_text("https://www.linkedin.com/jobs/view/1")

    assert result.ok  # still usable — we do not throw it away
    assert result.warning
    assert "sign-in" in result.warning


def test_fetch_does_not_warn_on_an_ordinary_posting(monkeypatch):
    body = "<html><body><p>" + ("We need a backend engineer. " * 40) + "</p></body></html>"
    _stub_httpx(monkeypatch, response=_FakeResponse(text=body))

    assert jd_service.fetch_jd_text("https://boards.example/1").warning is None


def test_fetch_reports_a_block_instead_of_raising(monkeypatch):
    """403 is the EXPECTED outcome on most boards. It must arrive as data the UI
    can print beside the paste box, never as a 500."""
    _stub_httpx(monkeypatch, response=_FakeResponse(status_code=403))

    result = jd_service.fetch_jd_text("https://www.linkedin.com/jobs/view/1")

    assert not result.ok
    assert result.text is None
    assert "403" in (result.error or "")


def test_fetch_reports_an_unreachable_host_instead_of_raising(monkeypatch):
    import httpx

    _stub_httpx(monkeypatch, raise_exc=httpx.ConnectError("nope"))

    result = jd_service.fetch_jd_text("https://nothing.example/jobs/1")

    assert not result.ok
    assert result.error


def test_fetch_rejects_a_js_shell_with_almost_no_text(monkeypatch):
    """The dangerous failure is not an error — it is an empty React shell whose
    nav links get filed as a job description."""
    _stub_httpx(monkeypatch, response=_FakeResponse(text="<html><body><div id=root></div></body>"))

    result = jd_service.fetch_jd_text("https://jobs.example/view/1")

    assert not result.ok
    assert "paste" in (result.error or "").lower()


def test_fetch_refuses_non_http_schemes():
    """The URL comes from a text field in a local app; it must not be talked into
    reading the filesystem."""
    assert not jd_service.fetch_jd_text("file:///etc/passwd").ok
    assert not jd_service.fetch_jd_text("").ok


def test_fetch_stores_nothing(monkeypatch):
    body = "<html><body><p>" + ("Prose about the role. " * 40) + "</p></body></html>"
    _stub_httpx(monkeypatch, response=_FakeResponse(text=body))
    opp = svc.create_opportunity(
        OpportunityCreate(company_name="Globex", jd_url="https://boards.example/jobs/1")
    )

    res = client.post(f"/api/opportunities/{opp.id}/jd/fetch")

    assert res.status_code == 200
    assert res.json()["ok"] is True
    # The point of the approve step: nothing is written until the human accepts.
    assert svc.get_opportunity(opp.id).jd_text is None


def test_fetch_unknown_opportunity_is_404():
    assert client.post("/api/opportunities/999999/jd/fetch").status_code == 404


# ── blurb side effects on update ─────────────────────────────────────────────


def test_setting_jd_text_fills_an_empty_blurb():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))

    updated = svc.update_opportunity(
        opp.id, OpportunityUpdate(jd_text="Own the ingestion platform.\n\nMore detail.")
    )

    assert updated.jd_blurb == "Own the ingestion platform."


def test_setting_jd_text_leaves_a_written_blurb_alone():
    """The derived blurb is a placeholder. A human's words outrank it."""
    opp = svc.create_opportunity(
        OpportunityCreate(company_name="Globex", jd_blurb="My own summary")
    )

    updated = svc.update_opportunity(opp.id, OpportunityUpdate(jd_text="Something else entirely."))

    assert updated.jd_blurb == "My own summary"


def test_an_explicit_blurb_wins_over_the_derived_one():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))

    updated = svc.update_opportunity(
        opp.id, OpportunityUpdate(jd_text="First paragraph.", jd_blurb="Hand written")
    )

    assert updated.jd_blurb == "Hand written"


# ── the URL-in-blurb repair ──────────────────────────────────────────────────


def test_a_url_shaped_blurb_moves_into_jd_url_on_the_next_jd_edit():
    """Three of the four populated blurbs in the real database are bare URLs,
    filed there before `jd_url` existed. Treat them as misfiled, not as blurbs."""
    opp = svc.create_opportunity(
        OpportunityCreate(company_name="Globex", jd_blurb="https://boards.example/jobs/7")
    )

    updated = svc.update_opportunity(opp.id, OpportunityUpdate(jd_text="The role, described."))

    assert updated.jd_url == "https://boards.example/jobs/7"
    assert updated.jd_blurb == "The role, described."  # refilled from the text


def test_a_url_shaped_blurb_is_not_moved_over_a_different_existing_url():
    """Two different URLs is information. Overwriting one with the other, or
    dropping either, loses something the user cannot get back."""
    opp = svc.create_opportunity(
        OpportunityCreate(
            company_name="Globex",
            jd_url="https://boards.example/canonical",
            jd_blurb="https://boards.example/other",
        )
    )

    updated = svc.update_opportunity(opp.id, OpportunityUpdate(jd_text="Described."))

    assert updated.jd_url == "https://boards.example/canonical"
    assert updated.jd_blurb == "https://boards.example/other"


def test_a_duplicate_url_blurb_is_cleared():
    opp = svc.create_opportunity(
        OpportunityCreate(
            company_name="Globex",
            jd_url="https://boards.example/jobs/7",
            jd_blurb="https://boards.example/jobs/7",
        )
    )

    updated = svc.update_opportunity(opp.id, OpportunityUpdate(jd_text="Described."))

    assert updated.jd_url == "https://boards.example/jobs/7"
    assert updated.jd_blurb == "Described."


def test_a_non_jd_edit_does_not_touch_the_blurb():
    """The repair rides along with a JD edit. Renaming a role must not silently
    rewrite two other columns."""
    opp = svc.create_opportunity(
        OpportunityCreate(company_name="Globex", jd_blurb="https://boards.example/jobs/7")
    )

    updated = svc.update_opportunity(opp.id, OpportunityUpdate(job_title="Staff Engineer"))

    assert updated.jd_blurb == "https://boards.example/jobs/7"
    assert updated.jd_url is None


# ── JD-note suggestions ──────────────────────────────────────────────────────


def _add_note(opp_id: int, title: str, body: str = "some body text") -> int:
    with get_conn() as conn:
        row = conn.execute(
            "INSERT INTO notes (opportunity_id, title, body, source) "
            "VALUES (%s, %s, %s, 'granola') RETURNING id",
            (opp_id, title, body),
        ).fetchone()
    return row["id"]


def test_suggestions_match_jd_titles_on_a_word_boundary():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    wanted = _add_note(opp.id, "JD - Staff Backend Engineer")
    also = _add_note(opp.id, "Job Description (copied)")
    _add_note(opp.id, "Call with Jordan")  # must NOT match "JD" inside a name

    suggested = {s.note_id for s in jd_service.suggest_jd_notes(opp.id)}

    assert suggested == {wanted, also}


def test_suggestions_prefer_the_fullest_note():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    _add_note(opp.id, "JD mention", body="short")
    full = _add_note(opp.id, "JD full text", body="x" * 5000)

    assert jd_service.suggest_jd_notes(opp.id)[0].note_id == full


def test_suggestions_ignore_dismissed_notes():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    note_id = _add_note(opp.id, "JD - old")
    with get_conn() as conn:
        conn.execute("UPDATE notes SET dismissed_at = now() WHERE id = %s", (note_id,))

    assert jd_service.suggest_jd_notes(opp.id) == []


def test_router_suggestions_endpoint():
    opp = svc.create_opportunity(OpportunityCreate(company_name="Globex"))
    _add_note(opp.id, "JD - Staff Engineer")

    res = client.get(f"/api/opportunities/{opp.id}/jd/suggestions")

    assert res.status_code == 200
    assert len(res.json()) == 1

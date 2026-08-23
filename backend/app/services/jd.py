"""Fetching a job description from its URL.  Best-effort, never load-bearing.

**Paste is the primary path.** Job boards are heavily JS-rendered and
bot-blocked: of the four `jd_url` values in the real database, one is LinkedIn
(blocks non-browsers outright), one is ADP WorkforceNow and one is Ashby (both
render the posting client-side, so the HTML that arrives contains no job
description at all). Realistically one in four fetches returns something useful.

That ratio drives the whole design:

* a failure is a NORMAL outcome, returned as data, never raised at the user
* nothing is written when a fetch fails — the paste box is still right there
* what came back is shown before it is trusted, because the failure mode that
  matters is not an error, it is a page of nav links quietly filed as a JD

Read-only and never retried in a loop: one request, short timeout, size cap.
"""

import httpx

from app.db import query
from app.jdtext import blurb_from_text, html_to_text
from app.models import JdFetchResult, JdSuggestion

#: One request, no retries. A JD fetch is a convenience; if the site is slow or
#: hostile the user pastes instead, which is faster than any retry policy.
_TIMEOUT = 10.0

#: Refuse to read an unbounded response into memory. A job description is a few
#: thousand characters; a megabyte means we are downloading something else.
_MAX_BYTES = 2_000_000

#: Below this, whatever came back is a cookie wall, a redirect stub, or an empty
#: JS shell — not a job description. Reported as a failure so the user pastes.
_MIN_USEFUL_CHARS = 400

#: Phrases that belong to a sign-in wall or consent interstitial, not to a job
#: description. Two or more of them means the fetch probably brought back the
#: page ABOUT the posting rather than the posting — measured against a real
#: LinkedIn URL in this pipeline, which returns 19k characters of chrome with
#: the description buried inside it.
#:
#: A WARNING, never a rejection. The text is often still usable, and a
#: classifier confident enough to throw it away would be wrong about some real
#: posting eventually. The human is already looking at the preview; this just
#: tells them what to look for.
_WALL_MARKERS = (
    "sign in",
    "join now",
    "agree & join",
    "create account",
    "accept cookies",
    "cookie policy",
    "enable javascript",
)

#: A plain browser UA. Not evasion — several boards 403 an empty UA outright,
#: and this is a single user reading a page they were sent a link to.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
}


def fetch_jd_text(url: str) -> JdFetchResult:
    """Fetch `url` and return its visible text, or an explicit failure.

    Never raises for an unreachable or hostile site: the caller's job is to show
    the outcome, and an exception would turn "this board blocks bots" — the
    expected case — into a 500.
    """
    url = (url or "").strip()
    if not url:
        return JdFetchResult(ok=False, error="No JD URL to fetch.")

    # http(s) only. The URL comes from a text field, and a local app should not
    # be persuaded to read file:// or hand out its own metadata endpoints.
    if not url.lower().startswith(("http://", "https://")):
        return JdFetchResult(ok=False, error="Only http(s) URLs can be fetched.")

    try:
        with httpx.Client(timeout=_TIMEOUT, follow_redirects=True, headers=_HEADERS) as client:
            response = client.get(url)
    except httpx.HTTPError as exc:
        return JdFetchResult(ok=False, error=f"Could not reach the page: {exc.__class__.__name__}")

    if response.status_code >= 400:
        return JdFetchResult(
            ok=False,
            error=(
                f"The site returned {response.status_code}. "
                "Job boards commonly block automated readers — paste the text instead."
            ),
        )

    if len(response.content) > _MAX_BYTES:
        return JdFetchResult(ok=False, error="That page is too large to read.")

    content_type = response.headers.get("content-type", "")
    if "html" in content_type:
        text = html_to_text(response.text)
    elif content_type.startswith("text/"):
        text = response.text.strip()
    else:
        return JdFetchResult(ok=False, error=f"That URL returned {content_type or 'binary data'}.")

    if len(text) < _MIN_USEFUL_CHARS:
        return JdFetchResult(
            ok=False,
            error=(
                "The page loaded but carried almost no text — usually a posting that "
                "renders in the browser. Paste the description instead."
            ),
        )

    lowered = text.lower()
    hits = [marker for marker in _WALL_MARKERS if marker in lowered]
    warning = None
    if len(hits) >= 2:
        warning = (
            "This looks like a sign-in or consent page — the description may be "
            "buried in site navigation. Check the preview before using it."
        )

    return JdFetchResult(
        ok=True,
        text=text,
        chars=len(text),
        blurb=blurb_from_text(text),
        warning=warning,
    )


#: Titles that suggest a note IS a job description rather than a conversation
#: about one. `\m`/`\M` are word boundaries, so "JD" matches but "Jordan" does
#: not — the cost of a false positive is a wrong proposal, which is cheap, but a
#: proposal that is wrong often stops being read.
_JD_TITLE_PATTERN = r"\mjd\M|job desc"


def suggest_jd_notes(opportunity_id: int) -> list[JdSuggestion]:
    """Synced notes on this opportunity whose title looks like a JD.

    A PROPOSAL the human accepts, never an automatic write. Title conventions
    are exactly the implicit knowledge this project keeps refusing to depend on:
    the folder-array-position bug and the `{company} - {POC}` parse were both
    "the name tells you what it is", and both were wrong at the edges. Surfacing
    a candidate costs nothing if it is wrong; applying one silently does not.

    Ordered longest-first: if several notes match, the fullest is most likely to
    be the actual description rather than a mention of one.
    """
    rows = query(
        """
        SELECT id AS note_id, title, occurred_at,
               COALESCE(length(body), 0) + COALESCE(length(transcript), 0) AS chars
        FROM notes
        WHERE opportunity_id = %(id)s
          AND dismissed_at IS NULL
          AND title ~* %(pattern)s
        ORDER BY chars DESC, id DESC
        """,
        {"id": opportunity_id, "pattern": _JD_TITLE_PATTERN},
    )
    return [JdSuggestion(**row) for row in rows]

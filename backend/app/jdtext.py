"""Pure text helpers for job descriptions — no SQL, no network, no I/O.

Separate from `services/jd.py` (which fetches) and importable by
`services/opportunities.py`, which may not import a sibling service module.
Everything here is a function of its arguments, so it is trivially testable and
has no ordering constraints.
"""

import re
from html.parser import HTMLParser

#: Elements whose *content* is markup machinery, never prose.
_SKIP_CONTENT = {"script", "style", "noscript", "template", "svg", "head"}

#: Elements that end a line of text when they close.
_BLOCK = {
    "p",
    "div",
    "br",
    "li",
    "ul",
    "ol",
    "tr",
    "table",
    "section",
    "article",
    "header",
    "footer",
    "nav",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}

_URL_RE = re.compile(r"^\s*https?://\S+\s*$", re.IGNORECASE)


class _TextExtractor(HTMLParser):
    """Strip tags, keeping block structure as blank lines.

    Deliberately crude. A real extractor (readability, trafilatura) is a
    dependency and a judgement call about which <div> is "the content" — and it
    would still be wrong on the JS-rendered boards that make up most of this
    pipeline. Crude-and-visible beats clever-and-silently-wrong: the caller
    shows the user what came back, so a page of nav links is obvious rather than
    quietly filed as a job description.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _SKIP_CONTENT:
            self._skip_depth += 1
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_CONTENT:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Visible text from an HTML document, block structure preserved as lines."""
    parser = _TextExtractor()
    parser.feed(html)
    text = "".join(parser.parts)
    # Collapse runs of spaces/tabs, then runs of blank lines, so the result is
    # readable as markdown rather than a wall of whitespace.
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def looks_like_url(value: str | None) -> bool:
    """True when the whole string is a bare http(s) URL and nothing else.

    Used to spot a `jd_blurb` that is actually a link — three of the four
    populated blurbs in the real database are URLs, filed there before there was
    a `jd_url` field to hold them.
    """
    return bool(value) and bool(_URL_RE.match(value or ""))


#: Shorter than this and a "paragraph" is a nav label, a button, or a heading —
#: "Skip to main content", "Expand search", "Sign in". Measured against a real
#: LinkedIn fetch, whose first six blocks are all chrome. A genuine opening
#: sentence of a job description is comfortably longer.
_MIN_BLURB_PARAGRAPH = 40


def blurb_from_text(text: str | None, *, limit: int = 280) -> str | None:
    """First non-empty paragraph of a JD, truncated. None when there is nothing.

    A PLACEHOLDER, not a feature. A real blurb is a summary, and summarising is
    LLM work that belongs to Phase B — writing a bad heuristic summariser now
    would be a thing to rip out then. The first paragraph is usually the role
    pitch, it is honest about what it is, and it costs nothing.

    Skips leading markdown headings, which are usually the job title rather than
    a description of it.
    """
    if not text or not text.strip():
        return None

    candidates = []
    for block in re.split(r"\n\s*\n", text.strip()):
        candidate = " ".join(block.split())
        if candidate and not candidate.startswith("#"):
            candidates.append(candidate)

    if not candidates:
        return None

    # Prefer the first SUBSTANTIAL paragraph, falling back to the first one of
    # any length. A preference rather than a filter: fetched pages open with nav
    # labels, but a hand-pasted JD may genuinely be one short line, and having no
    # blurb at all would be worse than having a terse one.
    chosen = next((c for c in candidates if len(c) >= _MIN_BLURB_PARAGRAPH), candidates[0])

    if len(chosen) <= limit:
        return chosen
    # Cut at a word boundary so the placeholder does not end mid-word.
    return f"{chosen[: limit - 1].rsplit(' ', 1)[0]}…"

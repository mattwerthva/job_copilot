"""Reading a Granola folder name as `{company} [- {role}] - {POC}`.

Pure functions, no SQL. Used to PREFILL a create-new-opportunity proposal, never
to write anything directly — a folder name is a convention the user maintains by
hand, and this project has been wrong twice already by treating a convention as
data (the folder-array-position bug, `{company} - {POC}` parsing in the sync UI).
A prefilled form the human corrects is cheap; a silent wrong write is not.

── the rule, and why it is not "everything after the first dash" ────────────
Measured against all 34 folder names in this pipeline: **13 carry a role segment
in the middle** — the shape is `{Company} - Sr BE SWE - {POC}`. Treating
everything after the first separator as the POC would invent 13 people named
things like "Sr BE SWE - Dana Whitfield".

So: **company is the FIRST segment, the POC is the LAST, and anything between
them is a role hint.** Correct on 31 of 34; the other 3 are single-segment
folders where "no POC" is the right answer anyway.

Both hyphen and en-dash are separators — five folders here use `–`, which is
what a Mac types when you put spaces around a hyphen. That is a trim, not a
guess: the alternative is silently failing on a seventh of the corpus.
"""

import re

#: Hyphen, en-dash, em-dash, with any surrounding whitespace.
_SEPARATOR = re.compile(r"\s*[-–—]\s*")

#: Segments that name nothing. `TBD` shows up as a *role* placeholder in three
#: folders here (`{Company} – TBD – {POC}`), and as a company in one. Same word,
#: same meaning as everywhere else in this app: absence, not a value.
_PLACEHOLDER = re.compile(r"^(?:tbd|unknown|n/a|\?+)$", re.IGNORECASE)


class FolderNameParts:
    """What a folder name appears to say. Every field may be None."""

    __slots__ = ("company", "job_title", "poc_name")

    def __init__(
        self,
        company: str | None = None,
        job_title: str | None = None,
        poc_name: str | None = None,
    ) -> None:
        self.company = company
        self.job_title = job_title
        self.poc_name = poc_name

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FolderNameParts):
            return NotImplemented
        return (self.company, self.job_title, self.poc_name) == (
            other.company,
            other.job_title,
            other.poc_name,
        )

    def __repr__(self) -> str:
        return (
            f"FolderNameParts(company={self.company!r}, "
            f"job_title={self.job_title!r}, poc_name={self.poc_name!r})"
        )


def _trim(segment: str) -> str:
    """Trim a segment and strip stray punctuation left by hand-typed names."""
    return segment.strip().strip("/").strip()


def _value(segment: str | None) -> str | None:
    """A segment's meaning: None when it is a placeholder rather than a name."""
    if not segment or _PLACEHOLDER.match(segment):
        return None
    return segment


def parse_folder_name(name: str | None) -> FolderNameParts:
    """Split a folder name into company / job title / POC.

    A single-segment name is a company (or a catch-all bucket like a
    low-interest pile) with no POC — which is the honest answer, not a failure.

    **Positions are assigned before placeholders are dropped.** Dropping first
    would collapse `tbd - {POC}` — a real folder in this pipeline — to a single
    segment and read the PERSON as the employer, which is precisely the mistake
    this parser exists to prevent. A placeholder holds its position and then
    resolves to None, exactly as an unknown employer does everywhere else.
    """
    if not name or not name.strip():
        return FolderNameParts()

    segments = [seg for seg in (_trim(s) for s in _SEPARATOR.split(name)) if seg]
    if not segments:
        return FolderNameParts()
    if len(segments) == 1:
        return FolderNameParts(company=_value(segments[0]))

    middle = [seg for seg in (_value(s) for s in segments[1:-1]) if seg]
    return FolderNameParts(
        company=_value(segments[0]),
        job_title=" - ".join(middle) or None,
        poc_name=_value(segments[-1]),
    )

"""Is the answer actually supported by what we gave it?  Phase C, Commit 4.

QUALITY IS DEFINED BEFORE IT IS MEASURED (`007_phase_c_plan.md` §4). This is one of
the three numbers, and it is the computed one.

The mechanism is Phase B's, unchanged and in a new place: every claim carries a
verbatim quote and CODE ASSERTS THE QUOTE IS REALLY THERE. The argument is the
same one that plan makes and it is the strongest in it —

    a quote is checkable and a number is not.

A self-reported confidence score cannot be audited by anything. A quote can be
looked up in the source text, which catches the failure that actually matters:
a plausible sentence the model produced from its own priors rather than from
this corpus.

So `groundedness` is `supported / total` — computed per answer, per arm, with
the unsupported spans NAMED. Not judged, not scored by another model. A brief
that invents a salary band scores 0.8 instead of 1.0 automatically, and says
which sentence did it.

`extract.normalise` is reused rather than reimplemented: rendered transcripts
wrap lines and carry speaker labels, so a faithfully copied quote differs from
its source by whitespace alone. One definition of "the same string" across the
whole project — the same reason `services/proposals.py` imports it.
"""

import re
from dataclasses import dataclass

from app.services.extract import normalise

#: Below this, a "quote" is a fragment: `"remote"` appears in almost any
#: transcript and asserting it proves nothing. Long enough to be evidence,
#: short enough that a real citation is not rejected for being terse.
MIN_QUOTE_CHARS = 12


@dataclass(frozen=True)
class Groundedness:
    """One answer's evidence, checked.

    `total == 0` means the answer cited nothing. That is NOT a score of 1.0 —
    it is a separate condition, and collapsing the two would let an answer with
    no evidence outscore one that cited five things and got one wrong.
    """

    supported: int
    total: int
    unsupported: tuple[str, ...]

    @property
    def score(self) -> float | None:
        return None if self.total == 0 else self.supported / self.total

    @property
    def cited_nothing(self) -> bool:
        return self.total == 0


#: What a citation actually looks like in practice, measured on the first real
#: run rather than assumed: the model emits markdown BLOCKQUOTES —
#:
#:     **1. Listed in a role's stack (note 18, 2026-08-03).** The summary reads:
#:
#:     > "Ideal stack: Node.js, TypeScript, REST APIs, microservices, SQL, Kafka"
#:
#: 808 straight quotes and 332 `note N` references across 20 answers, and not a
#: single curly quote or backtick.
#:
#: THE FIRST VERSION OF THIS FILE PAIRED QUOTE CHARACTERS NAIVELY and scored
#: 0.57 — a number that was mostly an artifact. Over a long markdown answer,
#: `"..."` matching from one quote character to the next pairs quote 1 with
#: quote 2 and quote 3 with quote 4, so ONE use of quotes for emphasis shifts
#: every pairing after it and the gaps between real citations get scored as
#: citations. That is where "and then, more honestly," and "Your anchor:" came
#: from — text between quotes, not text inside them.
#:
#: A quote is still what makes this checkable rather than a self-reported score.
#: What changed is refusing to guess at which spans were meant as evidence.
_BLOCKQUOTE = re.compile(r"^\s*>\s*(.+)$", re.MULTILINE)

#: An inline citation must not cross a line: a "quote" spanning a blank line and
#: a markdown heading is a pairing accident, not a citation.
#: Curly quotes are accepted even though the first real run produced ZERO of
#: them across 20 answers — one character class is cheaper than the day a model
#: revision starts emitting them and the metric silently drops to zero.
_INLINE = re.compile(r'["\u201c]([^"\u201c\u201d\n]{12,})["\u201d]')

#: Trailing punctuation the model adds when a quote is spliced into a sentence.
#: Dropping it is not fuzzy matching — the failure it fixes is a comma the
#: source never had, not a word the source never had.
_EDGE = " \t\n.,;:!?\u2014-\u201c\u201d\"'"


def extract_citations(answer: str) -> list[str]:
    """The spans the answer actually offers as evidence.

    Blockquotes first, because that is what the model emits unprompted. Inline
    quotes are taken too, but only within a line — see `_INLINE`.
    """
    seen: list[str] = []
    for line in _BLOCKQUOTE.findall(answer):
        inner = _INLINE.findall(line)
        seen.extend(inner if inner else [line])
    for block in _BLOCKQUOTE.split(answer)[::2]:  # the non-blockquote remainder
        seen.extend(_INLINE.findall(block))

    out: list[str] = []
    for raw in seen:
        cleaned = raw.strip(_EDGE)
        if len(cleaned) >= MIN_QUOTE_CHARS and cleaned not in out:
            out.append(cleaned)
    return out


def check(answer: str, context: str) -> Groundedness:
    """Every quoted span in `answer`, looked up in `context`."""
    haystack = normalise(context)
    quotes = extract_citations(answer)

    unsupported = tuple(q for q in quotes if normalise(q) not in haystack)
    return Groundedness(
        supported=len(quotes) - len(unsupported), total=len(quotes), unsupported=unsupported
    )

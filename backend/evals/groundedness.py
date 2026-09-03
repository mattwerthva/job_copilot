"""Is the answer actually supported by what we gave it?  Phase C, Commit 4.

QUALITY IS DEFINED BEFORE IT IS MEASURED (`phase_c_plan.md` §4). This is one of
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

#: Quotes the answer is expected to carry. Markdown emphasis and code spans are
#: not quotes, so only real quotation marks count — including the curly ones a
#: model reaches for unprompted.
_QUOTE = re.compile(r"[\"“](?P<text>[^\"”]{12,})[\"”]")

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


def check(answer: str, context: str) -> Groundedness:
    """Every quoted span in `answer`, looked up in `context`."""
    haystack = normalise(context)
    quotes = [m.group("text").strip() for m in _QUOTE.finditer(answer)]
    quotes = [q for q in quotes if len(q) >= MIN_QUOTE_CHARS]

    unsupported = tuple(q for q in quotes if normalise(q) not in haystack)
    return Groundedness(
        supported=len(quotes) - len(unsupported), total=len(quotes), unsupported=unsupported
    )

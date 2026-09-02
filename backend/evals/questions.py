"""Load the question set.  OWNER: Phase C, Commit 1.

THE COMMITTED FILE CARRIES THE SHAPE; THE GITIGNORED ONE CARRIES THE VALUES.

`questions.example.json` uses the fictional cast (`CLAUDE.md`) and is committed.
`questions.local.json` holds the real questions — which name real companies —
and is gitignored. The loader prefers the local file when it exists.

That split is the same rule the rest of this repo follows for fixtures: keep the
*shape* real, because the shape is what the code and the tests are exercising;
invent the values. It also means the suite runs against the example only, so a
fresh clone can run the tests with no live database, no API key, and no real
name anywhere near it.
"""

import json
from dataclasses import dataclass
from pathlib import Path

_HERE = Path(__file__).parent
EXAMPLE_PATH = _HERE / "questions.example.json"
LOCAL_PATH = _HERE / "questions.local.json"


@dataclass(frozen=True)
class Question:
    id: str
    category: str
    question: str
    expected_answer: str
    expected_note_ids: tuple[int, ...] = ()
    scope_opportunity_names: tuple[str, ...] = ()
    notes: str = ""

    @property
    def is_structured(self) -> bool:
        """Category D — really a SQL query wearing a natural-language coat.

        Scored, then EXCLUDED from the headline comparison. These exist to catch
        a specific way the evaluation could be wrong: if retrieval's losses
        concentrate here, the harness is working and the finding is "this class
        of question wants a tool call" — a Phase E conclusion, not a Phase C
        one. Leaving them out entirely would mean never surfacing it.
        """
        return self.category == "D"


def load(path: Path | None = None) -> list[Question]:
    """The question set — local when present, else the committed example."""
    if path is None:
        path = LOCAL_PATH if LOCAL_PATH.exists() else EXAMPLE_PATH
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        Question(
            id=q["id"],
            category=q["category"],
            question=q["question"],
            expected_answer=q.get("expected_answer", ""),
            expected_note_ids=tuple(q.get("expected_note_ids", ())),
            scope_opportunity_names=tuple(q.get("scope_opportunity_names", ())),
            notes=q.get("notes", ""),
        )
        for q in raw["questions"]
    ]


def scored(questions: list[Question]) -> list[Question]:
    """The headline set — everything except the structured-query controls."""
    return [q for q in questions if not q.is_structured]

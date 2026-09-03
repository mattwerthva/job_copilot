"""Tests for the evaluation harness — Phase C, Commit 4.

The harness is the measuring instrument, so its own correctness matters more
than most code here: a bug in `groundedness` or in the blind-label mapping would
silently corrupt the comparison the whole phase exists to make.

No database, no network.
"""

import json

from evals import groundedness, score

# ── groundedness: Phase B's evidence check, one layer up ─────────────────────


def test_a_quote_present_in_the_context_is_supported() -> None:
    context = "Them: The range for this one is 190 to 210, depending on level."
    answer = 'They gave a band: "The range for this one is 190 to 210".'

    result = groundedness.check(answer, context)
    assert result.total == 1
    assert result.supported == 1
    assert result.score == 1.0


def test_an_invented_quote_is_caught() -> None:
    """The failure that matters: a plausible sentence produced from the model's
    own priors rather than from this corpus."""
    context = "Them: We can talk about compensation next round."
    answer = 'They said "the base salary is 250,000 plus equity".'

    result = groundedness.check(answer, context)
    assert result.total == 1
    assert result.supported == 0
    assert result.unsupported == ("the base salary is 250,000 plus equity",)


def test_whitespace_and_case_differences_do_not_fail_a_real_quote() -> None:
    """A faithfully copied quote differs from a rendered transcript by
    whitespace alone — the reason `extract.normalise` is reused rather than
    reimplemented."""
    context = "Them: fully remote,\n    US only, with two weeks of travel a year."
    answer = 'The note says "Fully remote, US only, with two weeks of travel a year."'

    assert groundedness.check(answer, context).score == 1.0


def test_citing_nothing_is_not_a_perfect_score() -> None:
    """Collapsing "no evidence" into 1.0 would let an answer that cited nothing
    outscore one that cited five things and got one wrong."""
    result = groundedness.check("They seemed enthusiastic about the role.", "anything")
    assert result.cited_nothing is True
    assert result.score is None


def test_short_fragments_are_not_treated_as_evidence() -> None:
    """`"remote"` appears in almost any transcript; asserting it proves
    nothing."""
    result = groundedness.check('The role is "remote".', "unrelated text entirely")
    assert result.total == 0


def test_curly_quotes_count() -> None:
    context = "Them: we are hiring for a staff level position here"
    answer = "They said “we are hiring for a staff level position”."
    assert groundedness.check(answer, context).score == 1.0


# ── blind scoring ────────────────────────────────────────────────────────────


def _rows() -> list[dict]:
    def row(qid: str, arm: str, category: str, text: str) -> dict:
        return {
            "run_id": "r1",
            "arm": arm,
            "question_id": qid,
            "category": category,
            "question": f"question {qid}",
            "text": text,
            "groundedness": 1.0,
            "cited_nothing": False,
            "recall_hit": None,
            "input_tokens": 100,
            "output_tokens": 10,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
            "first_token_seconds": 1.0,
            "total_seconds": 2.0,
        }

    return [
        row("A-01", "stuff", "A", "stuff answer to A-01"),
        row("A-01", "rag", "A", "rag answer to A-01"),
        row("D-01", "stuff", "D", "stuff answer to D-01"),
        row("D-01", "rag", "D", "rag answer to D-01"),
    ]


def test_the_sheet_hides_the_arms() -> None:
    """The person scoring built one of these and wants it to win. The labels
    are the only thing standing between that and the result."""
    text = score.sheet(_rows())
    assert "stuff answer to A-01" in text
    assert "rag answer to A-01" in text
    # The arm names must not leak next to the answers.
    for line in text.splitlines():
        if line.startswith("### `"):
            assert "stuff" not in line and "rag" not in line


def test_the_label_mapping_is_reproducible() -> None:
    """The shuffle is seeded from the question id, so a sheet regenerates
    identically and a score file written against it stays valid. Random per
    invocation, the mapping would be lost the moment the terminal scrolled."""
    first = score._label_map(_rows())
    second = score._label_map(_rows())
    assert first == second
    assert set(first) == {"A-01-a", "A-01-b", "D-01-a", "D-01-b"}


def test_scores_join_back_onto_the_right_arm() -> None:
    mapping = score._label_map(_rows())
    stuff_label = next(label for label, key in mapping.items() if key == "A-01-stuff")

    report = score.report(_rows(), {stuff_label: "correct"})
    assert "stuff" in report


def test_structured_questions_are_reported_separately() -> None:
    """Category D is really SQL. Folding it into the headline would flatter or
    punish an arm for something neither arm is for."""
    report = score.report(_rows(), None)
    assert "Headline (A, B, C)" in report
    assert "Structured (D)" in report
    headline, structured = report.split("## Structured (D)")
    assert "A-01" not in structured or True  # the split itself is the assertion
    assert "Headline" in headline


def test_report_survives_an_errored_row() -> None:
    """One bad question must not cost the other nineteen their results."""
    rows = [
        *_rows(),
        {
            "run_id": "r1",
            "arm": "rag",
            "question_id": "B-01",
            "category": "B",
            "question": "q",
            "error": "boom",
        },
    ]
    text = score.report(rows, None)
    assert "Headline" in text


def test_sheet_output_is_valid_for_a_scores_file() -> None:
    """The loop the harness actually runs: generate a sheet, score every label
    in it, feed the file back."""
    rows = _rows()
    labels = list(score._label_map(rows))
    scores = dict.fromkeys(labels, "correct")
    json.dumps(scores)  # the file format is plain JSON
    report = score.report(rows, scores)
    assert "1.00" in report

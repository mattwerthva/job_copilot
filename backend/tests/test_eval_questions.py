"""The committed question set is a contract, not a scratch file.

It is what Phase C items 4 and 6 are BOTH scored on, and Phase D reuses it
unchanged — so its shape is worth asserting. No database, no network.
"""

from evals import questions


def test_example_set_loads_and_has_the_agreed_shape() -> None:
    """Counts were fixed in `007_phase_c_plan.md` §3 BEFORE anything was built.

    A question set that grows to fit whichever arm is winning is not a test, so
    the agreed distribution is asserted rather than left to drift.

    D-05 was added on 2026-09-16 (`requirements/011_pipeline_ledger.md`). It is a
    category D question, so the scored headline set is unchanged at 16.
    """
    qs = questions.load(questions.EXAMPLE_PATH)
    assert len(qs) == 21

    by_category = {c: sum(1 for q in qs if q.category == c) for c in "ABCD"}
    assert by_category == {"A": 6, "B": 6, "C": 4, "D": 5}


def test_ids_are_unique() -> None:
    qs = questions.load(questions.EXAMPLE_PATH)
    assert len({q.id for q in qs}) == len(qs)


def test_structured_questions_are_excluded_from_the_headline() -> None:
    """Category D is really SQL. It is scored and then held out — scoring
    retrieval on questions that are structured queries makes retrieval look bad
    and teaches nothing (`TODO_features.md`)."""
    qs = questions.load(questions.EXAMPLE_PATH)
    headline = questions.scored(qs)

    assert len(headline) == 16
    assert all(not q.is_structured for q in headline)
    assert {q.id for q in qs} - {q.id for q in headline} == {"D-01", "D-02", "D-03", "D-04", "D-05"}


def test_the_committed_set_uses_the_fictional_cast_only() -> None:
    """This repo is shared. The committed file carries the SHAPE; the real
    values live in the gitignored local file (`007_phase_c_plan.md` §3)."""
    allowed = {"Acme", "Globex", "Initech", "Northwind", "Contoso", "Helix Systems"}
    for q in questions.load(questions.EXAMPLE_PATH):
        for name in q.scope_opportunity_names:
            assert name in allowed, f"{q.id} names {name!r}, which is not in the fictional cast"


def test_loader_prefers_the_local_file_when_present(tmp_path) -> None:
    local = tmp_path / "questions.local.json"
    local.write_text(
        '{"questions": [{"id": "X-01", "category": "A", "question": "q", "expected_answer": "a"}]}',
        encoding="utf-8",
    )
    assert [q.id for q in questions.load(local)] == ["X-01"]

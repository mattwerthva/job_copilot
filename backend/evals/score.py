"""Blind scoring, and the report.  Phase C, Commit 4.

    uv run python -m evals.score sheet   > sheet.md    # unlabelled, shuffled
    uv run python -m evals.score report                # joins scores back on

WHY BLIND. The person scoring built one of the arms and wants it to win. That is
not a character flaw, it is the default condition of anyone evaluating their own
work, and it costs one function to remove: write both arms' answers with the arm
labels stripped and the order shuffled, score them, then join the labels back.

WHY A HUMAN AND NOT AN LLM JUDGE. A judge is itself a component that has to be
validated against human labels before its output means anything, and using an
unvalidated one to settle this phase's central comparison would put an unmeasured
instrument inside the measurement. Twenty questions times two arms is forty
judgments — an evening, not a project. A judge is a good Phase D/E build
PRECISELY BECAUSE Phase C will have produced the labels to validate it against.

The shuffle is seeded from the run id, so a sheet regenerates identically and a
score file written against it stays valid. Random per invocation, the mapping
would be lost the moment the terminal scrolled.
"""

import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

from evals.run import RESULTS_DIR

SCORES = {"correct": 1.0, "partial": 0.5, "wrong": 0.0}


def _load(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for path in paths:
        with path.open(encoding="utf-8") as handle:
            rows.extend(json.loads(line) for line in handle if line.strip())
    return rows


def _blind_key(row: dict) -> str:
    """A stable, arm-free handle for one answer."""
    return f"{row['question_id']}-{row['arm']}"


def sheet(rows: list[dict]) -> str:
    """A markdown scoring sheet with the arms hidden and the order shuffled."""
    by_question: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if "error" not in row:
            by_question[row["question_id"]].append(row)

    out = [
        "# Blind scoring sheet",
        "",
        "Score each answer `correct` / `partial` / `wrong` against the expected",
        "answer written before the run. The arms are hidden on purpose.",
        "",
        'Write scores into a JSON file as {"<label>": "correct", ...} and pass',
        "it to `evals.score report`.",
        "",
    ]

    for question_id in sorted(by_question):
        candidates = by_question[question_id]
        # Seeded on the question id so the sheet is reproducible.
        random.Random(question_id).shuffle(candidates)
        out.append(f"## {question_id} — {candidates[0]['question']}")
        out.append("")
        for index, row in enumerate(candidates):
            label = f"{question_id}-{chr(ord('a') + index)}"
            out.append(f"### `{label}`")
            out.append("")
            out.append(row["text"])
            out.append("")
    return "\n".join(out)


def _label_map(rows: list[dict]) -> dict[str, str]:
    """label -> blind key, regenerated with the same seed as the sheet."""
    by_question: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if "error" not in row:
            by_question[row["question_id"]].append(row)

    mapping: dict[str, str] = {}
    for question_id, candidates in by_question.items():
        random.Random(question_id).shuffle(candidates)
        for index, row in enumerate(candidates):
            mapping[f"{question_id}-{chr(ord('a') + index)}"] = _blind_key(row)
    return mapping


def report(rows: list[dict], scores: dict[str, str] | None) -> str:
    """Per-arm, per-category numbers.

    Category D is reported SEPARATELY and excluded from the headline. Those
    questions are really SQL, and folding them in would either flatter or punish
    an arm for something neither arm is for — see `007_phase_c_plan.md` §3.
    """
    mapping = _label_map(rows)
    by_key = {_blind_key(r): r for r in rows if "error" not in r}

    correctness: dict[str, float] = {}
    for label, verdict in (scores or {}).items():
        key = mapping.get(label)
        if key and verdict in SCORES:
            correctness[key] = SCORES[verdict]

    arms = sorted({r["arm"] for r in rows})
    out = ["# Phase C evaluation", ""]

    for headline, categories in (("Headline (A, B, C)", "ABC"), ("Structured (D)", "D")):
        out.append(f"## {headline}")
        out.append("")
        out.append(
            "| arm | n | correctness | groundedness | cited nothing | "
            "recall@k | $ in | first token | total |"
        )
        out.append("|---|---|---|---|---|---|---|---|---|")
        for arm in arms:
            subset = [r for r in by_key.values() if r["arm"] == arm and r["category"] in categories]
            if not subset:
                continue
            scored = [correctness[_blind_key(r)] for r in subset if _blind_key(r) in correctness]
            grounded = [r["groundedness"] for r in subset if r.get("groundedness") is not None]
            recalls = [r["recall_hit"] for r in subset if r.get("recall_hit") is not None]
            first = [r["first_token_seconds"] for r in subset if r.get("first_token_seconds")]
            total = [r["total_seconds"] for r in subset if r.get("total_seconds")]
            dollars = sum(
                (r.get("input_tokens") or 0) * 5 / 1_000_000
                + (r.get("cache_creation_tokens") or 0) * 6.25 / 1_000_000
                + (r.get("cache_read_tokens") or 0) * 0.5 / 1_000_000
                for r in subset
            )
            out.append(
                f"| {arm} | {len(subset)} | "
                f"{_mean(scored)} | {_mean(grounded)} | "
                f"{sum(1 for r in subset if r.get('cited_nothing'))} | "
                f"{_mean(recalls)} | ${dollars:.2f} | "
                f"{_mean(first)}s | {_mean(total)}s |"
            )
        out.append("")

    # The losses, named. Phase C's plan commits to reporting these rather than
    # letting them be explained away after the fact.
    if len(arms) > 1 and correctness:
        out.append("## Where each arm loses")
        out.append("")
        for question_id in sorted({r["question_id"] for r in by_key.values()}):
            per_arm = {
                r["arm"]: correctness.get(_blind_key(r))
                for r in by_key.values()
                if r["question_id"] == question_id
            }
            graded = {a: s for a, s in per_arm.items() if s is not None}
            if len(graded) > 1 and len(set(graded.values())) > 1:
                best = max(graded, key=lambda a: graded[a])
                worst = min(graded, key=lambda a: graded[a])
                out.append(f"- **{question_id}** — {best} beat {worst} ({graded})")
        out.append("")

    return "\n".join(out)


def _mean(values: list) -> str:
    numeric = [float(v) for v in values if v is not None]
    return f"{statistics.mean(numeric):.2f}" if numeric else "—"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Blind scoring sheet and report.")
    parser.add_argument("command", choices=["sheet", "report"])
    parser.add_argument("--results", default=None, help="glob under evals/results/")
    parser.add_argument("--scores", default=None, help="JSON of {label: verdict}")
    args = parser.parse_args(argv)

    paths = sorted(RESULTS_DIR.glob(args.results or "*.jsonl"))
    if not paths:
        print("no result files — run `python -m evals.run` first")
        return 1
    rows = _load(paths)

    if args.command == "sheet":
        print(sheet(rows))
        return 0

    scores = json.loads(Path(args.scores).read_text(encoding="utf-8")) if args.scores else None
    if scores is None:
        print(
            "# note: no --scores file, so correctness is blank.\n"
            "# The computed numbers below stand on their own.\n"
        )
    print(report(rows, scores))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

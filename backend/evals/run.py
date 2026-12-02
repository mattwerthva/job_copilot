"""Run the question set through one arm and record what happened.

    uv run python -m evals.run --arm stuff            # the control
    uv run python -m evals.run --arm stuff --dry-run  # cost first, no API calls

WHY THIS EXISTS BEFORE RETRIEVAL DOES (`007_phase_c_plan.md` Commit 4). Running the
baseline while there is only ONE arm means the control numbers get recorded
without knowing what they will be compared against, and "quality was defined
before results" stays true rather than becoming a claim. It also means that if
the baseline turns out to be good enough on the cross-corpus questions, that is
a real finding about this corpus — worth having BEFORE spending a commit on
embeddings.

THE ARM IS A PARAMETER, NOT A CODE PATH. Phase D re-implements retrieval on
LangChain and scores it against these same numbers; that comparison is the whole
point of Phase D, so it must be a join over runs rather than a rewrite. Hence:

  * results are keyed by (run_id, question_id, arm) in one append-only JSONL;
  * an arm is a function of (question) -> Answer, and nothing else here knows
    which one it is holding.

Results land in `evals/results/`, which is GITIGNORED — they contain real
answers about real companies. The harness and the schema are committed.
"""

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app import anthropic_client
from app.config import get_settings
from app.services import chat as chat_service
from app.services import retrieval as retrieval_service
from evals import groundedness
from evals.questions import Question, load

RESULTS_DIR = Path(__file__).parent / "results"


@dataclass
class Answer:
    """One arm's response to one question, and what it cost."""

    text: str
    context_chars: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    #: Chunk ids the arm retrieved. Empty for every stuffing arm — the field
    #: exists so the retrieval arm needs no schema change in Commit 6.
    retrieved_chunk_ids: list[int] = field(default_factory=list)
    retrieved_note_ids: list[int] = field(default_factory=list)
    #: Time to FIRST token, separately from total. Streaming makes these
    #: different numbers and the first is what a user experiences: a retrieval
    #: arm that halves total time but adds an embedding round-trip before the
    #: first token can feel slower.
    first_token_seconds: float | None = None
    total_seconds: float | None = None


def stuff_arm(question: Question) -> Answer:
    """The control: hand the model everything in scope and ask.

    Scope comes from the question itself, so a per-opportunity question is
    answered from that opportunity and a corpus question from the corpus — the
    same `ChatScope` the chat threads and (in Commit 6) the retriever use, so
    the arms cannot disagree about what they were looking at.
    """
    scope = _scope_for(question)
    context, _resolved = chat_service.build_context(scope)

    started = time.monotonic()
    first_token: float | None = None
    parts: list[str] = []
    usage: anthropic_client.StreamedText | None = None

    for chunk in anthropic_client.stream_text(
        instructions=chat_service._INSTRUCTIONS,
        stable=context,
        volatile=question.question,
    ):
        if isinstance(chunk, anthropic_client.StreamedText):
            usage = chunk
        else:
            if first_token is None:
                first_token = time.monotonic() - started
            parts.append(chunk)

    return Answer(
        text="".join(parts),
        context_chars=len(context),
        input_tokens=usage.input_tokens if usage else None,
        output_tokens=usage.output_tokens if usage else None,
        cache_read_tokens=usage.cache_read_input_tokens if usage else None,
        cache_creation_tokens=usage.cache_creation_input_tokens if usage else None,
        first_token_seconds=first_token,
        total_seconds=time.monotonic() - started,
    )


class UnresolvedScope(LookupError):
    """A question named opportunities that do not exist in this database."""


def _scope_for(question: Question) -> chat_service.ChatScope:
    """Resolve a question's named opportunities to ids.

    Names rather than ids in the question file so the COMMITTED example can use
    the fictional cast and the gitignored local file can name the real ones,
    without the two files having different shapes.

    A NAME THAT RESOLVES TO NOTHING IS AN ERROR, not an empty scope. Empty means
    "the whole corpus" everywhere else in this codebase, so falling through
    would silently turn a per-opportunity question into a corpus-wide one — and
    then score the arms on a question neither was asked. That is the same
    silent-widening failure the thread scope is fixed at creation to prevent,
    and here it would corrupt the measurement rather than the bill.

    Surfaced loudly because the realistic cause is mundane: running the harness
    against the committed example question set, whose fictional cast does not
    exist in a real database.
    """
    if not question.scope_opportunity_names:
        return chat_service.ChatScope()

    from app.db import query

    rows = query(
        """
        SELECT o.id FROM opportunities o
        JOIN companies c ON c.id = o.company_id
        WHERE lower(c.name) = ANY(%(names)s) AND o.kind = 'pipeline'
        """,
        {"names": [n.lower() for n in question.scope_opportunity_names]},
    )
    if not rows:
        raise UnresolvedScope(
            f"{question.id} names {list(question.scope_opportunity_names)}, "
            "which matches no opportunity in this database — "
            "an unresolved scope would silently become the whole corpus. "
            "Is evals/questions.local.json present?"
        )
    return chat_service.ChatScope(opportunity_ids=tuple(r["id"] for r in rows))


def rag_arm(question: Question) -> Answer:
    """The treatment: summaries in context, transcript chunks retrieved.

    A HYBRID, and it is named as one so the comparison is not quietly testing a
    weaker version. Summaries are not embedded — all 101 fit in context at 82K
    tokens — so retrieval's job is the transcripts, which do not. Retrieval
    contributes ~4,700 tokens against those 82K: it is the SMALL half of this
    arm's context, which is easy to forget when reading the numbers.

    Scope is the same object the stuffing arm uses, so the two arms cannot
    disagree about what they were allowed to look at.
    """
    scope = _scope_for(question)

    retrieval_started = time.monotonic()
    chunks = retrieval_service.retrieve(question.question, scope=scope)
    retrieval_seconds = time.monotonic() - retrieval_started

    summaries, _resolved = chat_service.build_context(scope, transcripts=False)
    context = f"{summaries}\n\n# Relevant transcript excerpts\n\n{retrieval_service.render(chunks)}"

    started = time.monotonic()
    first_token: float | None = None
    parts: list[str] = []
    usage: anthropic_client.StreamedText | None = None

    for chunk in anthropic_client.stream_text(
        instructions=chat_service._INSTRUCTIONS,
        stable=context,
        volatile=question.question,
    ):
        if isinstance(chunk, anthropic_client.StreamedText):
            usage = chunk
        else:
            if first_token is None:
                first_token = time.monotonic() - started
            parts.append(chunk)

    return Answer(
        text="".join(parts),
        context_chars=len(context),
        input_tokens=usage.input_tokens if usage else None,
        output_tokens=usage.output_tokens if usage else None,
        cache_read_tokens=usage.cache_read_input_tokens if usage else None,
        cache_creation_tokens=usage.cache_creation_input_tokens if usage else None,
        retrieved_chunk_ids=[c.id for c in chunks],
        retrieved_note_ids=sorted({c.note_id for c in chunks}),
        # The embedding round-trip is charged to time-to-first-token, because
        # that is where the user feels it. An arm that halves TOTAL time but
        # adds a second before the first token can feel slower, and one
        # combined number would hide that.
        first_token_seconds=(first_token + retrieval_seconds) if first_token else None,
        total_seconds=time.monotonic() - started + retrieval_seconds,
    )


def _rechunk_texts(chunk_ids: list[int]) -> list[tuple[int, int, str]]:
    """Re-read the chunks an arm was given, for the groundedness check."""
    from app.db import query

    rows = query(
        "SELECT id, note_id, content FROM chunks WHERE id = ANY(%(ids)s)", {"ids": chunk_ids}
    )
    return [(r["id"], r["note_id"], r["content"]) for r in rows]


ARMS: dict[str, Callable[[Question], Answer]] = {"stuff": stuff_arm, "rag": rag_arm}


def run(arm: str, questions: list[Question], run_id: str) -> list[dict]:
    """Every question through one arm. Failures are recorded, not fatal.

    A question that errors becomes a row with `error` set, so one bad question
    does not cost the other nineteen their results — the same rule Phase B's
    batch collection follows.
    """
    answer_for = ARMS[arm]
    rows: list[dict] = []

    for question in questions:
        print(f"[{arm}] {question.id} …", flush=True)
        row = {
            "run_id": run_id,
            "arm": arm,
            "question_id": question.id,
            "category": question.category,
            "question": question.question,
            # Separates runs before and after a context change (v2 = the
            # pipeline ledger), since a run id alone says only WHEN.
            "prompt_version": get_settings().brief_prompt_version,
            "recorded_at": datetime.now(UTC).isoformat(),
        }
        try:
            answer = answer_for(question)
        except Exception as exc:  # noqa: BLE001 — one failure must not end the run
            row["error"] = f"{type(exc).__name__}: {exc}"
            rows.append(row)
            continue

        # Checked against WHAT THIS ARM WAS ACTUALLY SHOWN, not the whole
        # corpus. Grading the retrieval arm against everything would pass a
        # quote from a chunk it never received — which is precisely the failure
        # groundedness exists to catch, inverted.
        if answer.retrieved_chunk_ids:
            summaries, _ = chat_service.build_context(_scope_for(question), transcripts=False)
            shown = summaries + retrieval_service.render(
                [
                    retrieval_service.RetrievedChunk(cid, nid, None, text, 0.0)
                    for cid, nid, text in _rechunk_texts(answer.retrieved_chunk_ids)
                ]
            )
        else:
            shown, _ = chat_service.build_context(_scope_for(question))
        grounded = groundedness.check(answer.text, shown)

        row.update(asdict(answer))
        row["groundedness"] = grounded.score
        row["cited_nothing"] = grounded.cited_nothing
        row["unsupported_quotes"] = list(grounded.unsupported)
        # Retrieval recall is computable only where the expected source is
        # known — category B in practice. Left None elsewhere rather than
        # defaulted to 0, which would drag the average down with questions the
        # metric does not apply to.
        row["recall_hit"] = (
            bool(set(question.expected_note_ids) & set(answer.retrieved_note_ids))
            if question.expected_note_ids and answer.retrieved_note_ids
            else None
        )
        rows.append(row)

    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the question set through one arm.")
    parser.add_argument("--arm", default="stuff", choices=sorted(ARMS))
    parser.add_argument("--only", help="comma-separated question ids")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="assemble the contexts and price them; make no API calls",
    )
    args = parser.parse_args(argv)

    questions = load()
    if args.only:
        wanted = {q.strip() for q in args.only.split(",")}
        questions = [q for q in questions if q.id in wanted]

    if args.dry_run:
        # PRICED BY SCOPE, NOT PER QUESTION, and the difference is not small.
        #
        # Every question with the same scope sends the same cached prefix, so
        # within one run only the FIRST of each scope pays the 1.25x write; the
        # rest pay the 0.1x read. Pricing each question as a fresh write
        # overstates a whole-corpus run by about 7x — and it would overstate it
        # in the direction that talks you out of running the control group,
        # which is the one thing this phase cannot skip.
        #
        # This is the same fact as `007_phase_c_plan.md` §1: retrieval's real
        # competitor is prompt caching, not naive stuffing. Here it shows up
        # inside the harness's own cost model.
        by_scope: dict[tuple, list] = {}
        unresolved = 0
        for question in questions:
            try:
                scope = _scope_for(question)
            except UnresolvedScope as exc:
                unresolved += 1
                print(f"{question.id:>5}  UNRESOLVED — {exc}")
                continue
            by_scope.setdefault((scope.opportunity_ids, scope.note_ids), []).append(question)

        total = 0.0
        for key, group in by_scope.items():
            estimate = chat_service.estimate(chat_service.ChatScope(*key))
            tokens = estimate.estimated_tokens
            first = tokens / 1_000_000 * 6.25
            rest = (len(group) - 1) * tokens / 1_000_000 * 0.50
            total += first + rest
            label = "whole corpus" if not key[0] and not key[1] else f"scope {key[0]}"
            print(
                f"{label:>28}  {len(group):>2} question(s)  {tokens:>9,} tok  "
                f"${first:.2f} first + ${rest:.2f} cached = ${first + rest:.2f}"
            )

        print(f"\n{len(questions)} questions, about ${total:.2f} for one arm of one run.")
        print("Output tokens are extra and small; scoring is free.")
        if unresolved:
            print(f"{unresolved} question(s) could not be scoped — fix before running for real.")
        return 0

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    rows = run(args.arm, questions, run_id)

    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{run_id}_{args.arm}.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")

    errors = sum(1 for r in rows if "error" in r)
    print(f"\nwrote {len(rows)} rows to {path}" + (f"  ({errors} errored)" if errors else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

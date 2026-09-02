"""The retroactive pass — read every note already in the database.  OWNER: Phase B, Commit 3.

    cd backend
    uv run python -m app.extract_all --dry-run              # what would be sent, and what it costs
    uv run python -m app.extract_all --opportunity 24,40    # rehearse on two whole arcs
    uv run python -m app.extract_all                        # the whole corpus
    uv run python -m app.extract_all --batch-id msgbatch_…  # collect a batch we already paid for

WHY THIS IS A COMMIT AND NOT A SCRIPT
-------------------------------------
The feature pays off the day it ships, not on the next sync: ninety-odd
conversations are already sitting in the database and the columns they could
fill are 0–43% populated. A one-shot run over the existing corpus IS the
feature. Being idempotent, resumable and honest about what it did are the parts
that make it worth keeping afterwards.

IT IS NOT A SECOND EXTRACTION PIPELINE
--------------------------------------
The Batch API replaces exactly one step — the API call. Everything on either
side of it is shared with the per-note button (`services.proposals.extract_note`):

    services.extract.build_request      compose the prompt        ← shared
    anthropic_client.submit_extraction_batch / iter_extraction_results
                                        the ONLY fork
    services.extract.result_from_parsed evidence + enum checks    ← shared
    services.proposals.record_extraction proposals + the stamp    ← shared

So a proposal created by this overnight run and one created by a click are the
same row by construction. See `services/extract.py` §Orchestration.

BACK UP FIRST. `alembic/env.py` dumps before migrations, but this run creates
hundreds of rows with no DDL, so nothing fires automatically — it is the commit
`next_steps.md` §4 ("backups cover migrations, not the data that actually
accrues") was written about:

    uv run python -c "from app import dbsafety; \\
        print(dbsafety.dump('postgresql://dev:devpass@localhost:5435/job_copilot', \\
                            label='pre_extract_all'))"

EXPECT TO THROW THE FIRST RUN AWAY. The first prompt will be wrong in ways only
bulk output reveals. `prompt_version` is stamped on every row so that undoing it
is one statement rather than an archaeology project — and it MUST carry the
status predicate, or it deletes the human's decisions and every refused value
comes straight back on the next pass:

    DELETE FROM field_proposals WHERE prompt_version = N AND status = 'pending';
"""

import argparse
import sys
import time
from collections import Counter

from app import anthropic_client
from app.config import get_settings
from app.models import NoteExtractRun
from app.services import extract
from app.services import notes as notes_service
from app.services import proposals as proposals_service

#: `custom_id` is how an unordered result line finds its note again. Results
#: come back in ANY order, so this — never position — is the join key.
_CUSTOM_ID_PREFIX = "note-"

#: Measured, not estimated: `phase_b_model_cost.md` §8 calibrated both figures
#: against real `usage` on this corpus (chars/token came out at 3.20, not the
#: assumed 4.00; per-call overhead at 1,589 tokens, not the assumed ~1,000 —
#: the derived JSON Schema is 1,077 of it, and schemas tokenise badly).
#:
#: Estimating with `tiktoken` would be wrong on principle, not just imprecise:
#: that is a different vendor's tokenizer for a different vendor's models.
_CHARS_PER_TOKEN = 3.20
_OVERHEAD_TOKENS_PER_CALL = 1_589

#: USD per million tokens, list price, checked 2026-08-26. Only used for the
#: estimate the confirmation prompt shows; nothing depends on it being current.
_PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}
_BATCH_DISCOUNT = 0.5


def _custom_id(note_id: int) -> str:
    return f"{_CUSTOM_ID_PREFIX}{note_id}"


def _note_id(custom_id: str) -> int:
    return int(custom_id.removeprefix(_CUSTOM_ID_PREFIX))


def _estimate(requests: list[extract.ExtractionRequest]) -> tuple[int, int, float]:
    """(input tokens, output tokens, USD) for a batched run. Rough, and says so."""
    chars = sum(len(r.system) + len(r.user) for r in requests)
    input_tokens = int(chars / _CHARS_PER_TOKEN) + _OVERHEAD_TOKENS_PER_CALL * len(requests)
    # §8 measured 401 output tokens per note at effort=medium, thinking on.
    output_tokens = 401 * len(requests)
    rate_in, rate_out = _PRICES.get(get_settings().anthropic_model, (5.00, 25.00))
    usd = (input_tokens * rate_in + output_tokens * rate_out) / 1_000_000 * _BATCH_DISCOUNT
    return input_tokens, output_tokens, usd


# ── the run ─────────────────────────────────────────────────────────────────


def select(args) -> list[dict]:
    """The outstanding notes, narrowed by whatever the caller asked for."""
    return notes_service.needing_extraction(
        get_settings().extraction_prompt_version,
        limit=args.limit,
        note_ids=args.notes,
        opportunity_ids=args.opportunity,
    )


def submit(notes: list[dict]) -> tuple[str, dict[int, extract.ExtractionRequest], list[int]]:
    """Build one request per note and send them as a single batch.

    Returns (batch id, requests by note id, note ids skipped for having no text).
    A note with no title, summary or transcript is answered without asking —
    the round trip could only come back empty, so it is stamped locally and
    never enters the batch.
    """
    requests: dict[int, extract.ExtractionRequest] = {}
    empty: list[int] = []

    for note in notes:
        request = extract.build_request(note)
        if request.source_text:
            requests[request.note_id] = request
        else:
            empty.append(request.note_id)

    items = [
        anthropic_client.BatchItem(_custom_id(nid), r.system, r.user) for nid, r in requests.items()
    ]
    batch_id = anthropic_client.submit_extraction_batch(items)
    return batch_id, requests, empty


def wait_for(batch_id: str, poll_seconds: int) -> anthropic_client.BatchProgress:
    """Poll until every request in the batch reaches a terminal state.

    Interrupting this loses NOTHING but the waiting: the batch id is a durable
    handle, results are retrievable for 29 days, and `--batch-id` picks up
    exactly here. That is the property that makes a crash mid-run cost zero
    rather than a second full-price pass.
    """
    while True:
        progress = anthropic_client.batch_progress(batch_id)
        print(
            f"  … {progress.finished} done "
            f"({progress.succeeded} ok, {progress.errored} errored, "
            f"{progress.expired} expired), {progress.processing} processing",
            flush=True,
        )
        if progress.ended:
            return progress
        time.sleep(poll_seconds)


def collect(
    results: list[anthropic_client.BatchExtraction],
    requests: dict[int, extract.ExtractionRequest],
) -> tuple[list[NoteExtractRun], list[tuple[int, str]]]:
    """Turn a finished batch's results into proposals. Returns (runs, failures).

    Takes decoded results rather than a batch id so the result file is fetched
    exactly once — the recovery path needs the same lines twice (to work out
    which notes were in the batch, and then to process them), and downloading
    them twice would make that path quietly different from the normal one.

    Every failure is COUNTED AND KEPT GOING. One unreadable response must not
    cost the other ninety their proposals — and because the note is only
    stamped after its proposals commit, a failed note stays outstanding and the
    next run picks it up with no bookkeeping of its own.
    """
    runs: list[NoteExtractRun] = []
    failures: list[tuple[int, str]] = []

    for result in results:
        note_id = _note_id(result.custom_id)
        request = requests.get(note_id)
        if request is None:
            failures.append((note_id, "result for a note this run did not submit"))
            continue
        if result.parsed is None:
            failures.append((note_id, result.error or "unknown failure"))
            continue

        extraction = extract.result_from_parsed(
            request,
            result.parsed,
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        runs.append(proposals_service.record_extraction(extraction))

    return runs, failures


def rebuild_requests(
    results: list[anthropic_client.BatchExtraction],
) -> tuple[dict[int, extract.ExtractionRequest], dict[int, dict]]:
    """Reconstruct the requests for a batch submitted by an earlier process.

    The recovery path has no memory of what it sent — a different process sent
    it — so the batch's own result lines are the record of which notes were in
    it, and the notes table supplies the rest.

    Sound because notes are effectively immutable once synced: rebuilding the
    prompt from the same row yields the same `source_text`, which is what the
    evidence check needs as its haystack. If that ever stops being true, this
    is the line that breaks — hence the note here rather than a silent assumption.
    """
    notes = notes_service.rows_by_ids([_note_id(r.custom_id) for r in results])
    requests = {note_id: extract.build_request(note) for note_id, note in notes.items()}
    return requests, notes


# ── the summary ─────────────────────────────────────────────────────────────


def note_line(run: NoteExtractRun) -> list[str]:
    """The per-note summary fragments: what was created, suppressed and dropped.

    EVERY OUTCOME NAMES ITS FIELD, and that is not cosmetic — it was the one
    thing the first live run could not answer about itself. A line reading
    `skip:matches_current×1` says a value was suppressed but not WHICH, so
    "the model correctly re-proposed the work_mode already on the row" and
    "the model never found work_mode at all" render identically. Those are
    opposite diagnoses: one means the prompt works, the other means it does
    not, and telling them apart required re-downloading the batch results.

    Nothing persists a skip — a suppressed value is deliberately not a row —
    so if this line does not say it, it is gone.
    """
    parts = [f"+{len(run.created)}" if run.created else " 0"]
    if run.created:
        parts.append(",".join(sorted(p.field.value for p in run.created)))
    if run.replaced:
        parts.append(f"replaced {run.replaced}")

    for label, items in (("skip", run.skipped), ("DROP", run.dropped)):
        by_reason: dict[str, list[str]] = {}
        for item in items:
            by_reason.setdefault(item.reason.value, []).append(item.field.value)
        for reason, fields in sorted(by_reason.items()):
            parts.append(f"{label}:{reason}({','.join(sorted(fields))})")

    return parts


def report(
    runs: list[NoteExtractRun],
    failures: list[tuple[int, str]],
    empty: list[int],
    notes: dict[int, dict],
    batch_id: str,
) -> None:
    """Print what happened, per note and in total.

    PER NOTE, IN REVIEW ORDER — chronological within each opportunity, so the
    output reads as a progression. An opportunity's facts arrive in layers: a
    recruiter screen states title, comp, location and work mode; a technical
    round two conversations later digs into the stack and restates none of it.
    A quiet late note is the model correctly declining to invent what was not
    said. Printed as a flat list it would look like a broken prompt, and
    "fixing" a working prompt is how this review goes wrong.

    `dropped` AND `skipped` STAY TWO NUMBERS. They answer different questions:

      dropped — the model failed OUR check (`extract.verify`): the quote is not
                in the note, or a closed-set value is outside its enum. A verdict
                on the model. THIS is the number that says change the prompt.
      skipped — the check passed on a value nobody needs to decide about
                (`ProposalSkipReason`): nothing to write to, the column already
                says it, or this exact value was refused before. A verdict on
                the corpus, and it says nothing about the prompt at all.

    Collapsed into one "did not propose" count, a run where the prompt worked
    perfectly on a settled pipeline would be indistinguishable from a run where
    it hallucinated on an empty one.
    """
    by_note = {run.note_id: run for run in runs}
    ordered = sorted(
        notes.values(),
        key=lambda n: (
            n["opportunity_id"] is None,
            n["opportunity_id"] or 0,
            n["occurred_at"] is None,
            n["occurred_at"],
            n["id"],
        ),
    )

    print("\n─── per note, in review order ───────────────────────────────────")
    current: object = object()
    for note in ordered:
        if note["opportunity_id"] != current:
            current = note["opportunity_id"]
            print(f"\nopportunity {current if current is not None else '— unattached —'}")

        run = by_note.get(note["id"])
        day = note["occurred_at"].date() if note["occurred_at"] else "—"
        chars = len(extract.build_source_text(note))
        head = f"  {day}  note {note['id']:>4}  {chars:>6,}ch"

        if note["id"] in empty:
            print(f"{head}  (no text — not sent)")
            continue
        if run is None:
            reason = next((why for nid, why in failures if nid == note["id"]), "not processed")
            print(f"{head}  ✗ {reason}")
            continue

        print(f"{head}  {'  '.join(note_line(run))}")

    created = sum(len(r.created) for r in runs)
    replaced = sum(r.replaced for r in runs)
    dropped = Counter(d.reason.value for r in runs for d in r.dropped)
    skipped = Counter(s.reason.value for r in runs for s in r.skipped)
    in_tokens = sum(r.input_tokens or 0 for r in runs)
    out_tokens = sum(r.output_tokens or 0 for r in runs)
    rate_in, rate_out = _PRICES.get(get_settings().anthropic_model, (5.00, 25.00))
    usd = (in_tokens * rate_in + out_tokens * rate_out) / 1_000_000 * _BATCH_DISCOUNT

    def _breakdown(counter: Counter) -> str:
        return " · ".join(f"{k} {v}" for k, v in sorted(counter.items())) or "—"

    print("\n─── totals ──────────────────────────────────────────────────────")
    print(f"notes      processed {len(runs)} · no text {len(empty)} · failed {len(failures)}")
    print(f"proposals  created {created} · replaced {replaced}")
    print(f"dropped    {sum(dropped.values()):<4} {_breakdown(dropped)}")
    print(f"skipped    {sum(skipped.values()):<4} {_breakdown(skipped)}")
    print(f"tokens     in {in_tokens:,} · out {out_tokens:,}   ≈ ${usd:.2f} (batched)")
    print(f"batch      {batch_id}")
    if failures:
        print("\nfailed notes stay unstamped — re-run to retry just those:")
        for note_id, why in failures:
            print(f"  note {note_id}: {why}")
    print(
        "\nto undo this batch (the status predicate is not optional — without it "
        f"you delete\nthe human's decisions too):\n  DELETE FROM field_proposals "
        f"WHERE prompt_version = {get_settings().extraction_prompt_version} "
        "AND status = 'pending';\n"
        "  UPDATE notes SET extracted_at = NULL, extraction_version = NULL "
        f"WHERE extraction_version = {get_settings().extraction_prompt_version};"
    )


# ── entry point ─────────────────────────────────────────────────────────────


def _ids(value: str) -> list[int]:
    return [int(v) for v in value.replace(",", " ").split()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="process at most N notes")
    parser.add_argument("--notes", type=_ids, help="only these note ids")
    parser.add_argument(
        "--opportunity",
        type=_ids,
        help="only notes on these opportunities — a whole arc reads as a progression",
    )
    parser.add_argument("--batch-id", help="collect an already-submitted batch; spends nothing new")
    parser.add_argument("--dry-run", action="store_true", help="show the selection and estimate")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation")
    parser.add_argument("--poll-seconds", type=int, default=anthropic_client.BATCH_POLL_SECONDS)
    args = parser.parse_args(argv)

    settings = get_settings()

    # Recovery path: the batch is already paid for, so never re-submit.
    if args.batch_id:
        print(f"collecting batch {args.batch_id} (already submitted — no new spend)")
        progress = wait_for(args.batch_id, args.poll_seconds)
        results = list(anthropic_client.iter_extraction_results(args.batch_id))
        requests, notes = rebuild_requests(results)
        runs, failures = collect(results, requests)
        report(runs, failures, [], notes, args.batch_id)
        return 0 if not failures and progress.ended else 1

    notes = select(args)
    if not notes:
        print("nothing to do — every selected note is already at the current prompt version")
        return 0

    requests_preview = [extract.build_request(n) for n in notes]
    sendable = [r for r in requests_preview if r.source_text]
    in_tokens, out_tokens, usd = _estimate(sendable)

    print(f"database  {settings.database_url.rsplit('/', 1)[-1]}")
    print(
        f"model     {settings.anthropic_model} · effort {settings.extraction_effort or '(unset)'}"
    )
    print(f"prompt    version {settings.extraction_prompt_version}")
    print(f"notes     {len(notes)} outstanding · {len(sendable)} with text to send")
    print(f"estimate  ~{in_tokens:,} in · ~{out_tokens:,} out   ≈ ${usd:.2f} batched")

    if args.dry_run:
        print("\n(dry run — nothing submitted)")
        return 0

    if not settings.anthropic_configured:
        print("\nANTHROPIC_API_KEY not configured — add an sk-ant- key to backend/.env")
        return 1

    if not args.yes:
        # This writes to the database holding the real pipeline. `next_steps.md`
        # §8 parks the dev/prod split and says why backup-before / restore-after
        # is adequate at this size — but only if the backup actually happened.
        answer = input("\nsubmit this batch? (did you back up first?) [y/N] ").strip().lower()
        if answer != "y":
            print("nothing submitted")
            return 1

    batch_id, requests, empty = submit(notes)
    print(f"\nbatch {batch_id} submitted — {len(requests)} requests")
    print("KEEP THAT ID. Interrupting is safe; results live 29 days:")
    print(f"  uv run python -m app.extract_all --batch-id {batch_id}\n")

    for note_id in empty:
        proposals_service.record_extraction(extract.empty_result(note_id))

    progress = wait_for(batch_id, args.poll_seconds)
    results = list(anthropic_client.iter_extraction_results(batch_id))
    runs, failures = collect(results, requests)
    report(runs, failures, empty, {n["id"]: n for n in notes}, batch_id)
    return 0 if not failures and progress.ended else 1


if __name__ == "__main__":
    sys.exit(main())

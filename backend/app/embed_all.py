"""Chunk and embed every transcript.  OWNER: Phase C, Commit 5.

    uv run python -m app.embed_all --dry-run    # chunk only, no API calls
    uv run python -m app.embed_all

Idempotent and resumable: it processes notes whose `embedding_version` is null
or behind, stamps each one only after its chunks commit, and can be re-run after
an interruption to pick up precisely what is left. Same shape as
`app.extract_all`, and for the same reason — "what still needs processing?"
should be a query, not a progress file that can disagree with the database.

A DRIVER, NOT THE WORK. The per-note logic is `chunks.embed_note`, which the
worker (`app.worker`) calls too — this is the same unit of work run serially
from a shell, for backfills and for when the worker is not running. It was
written as "not a queue" for a one-shot pass over ~100 documents; the queue
arrived in Phase E Commit 0c (`processing_pipeline.md` §7), and the useful
properties this already had — idempotence, a processing-state column — are
what made that cheap.

BACK UP FIRST. This writes thousands of rows with no DDL, so `alembic/env.py`'s
automatic dump does not cover it.
"""

import argparse
import sys

from app.services import chunking, embeddings
from app.services import chunks as chunks_service


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chunk and embed every transcript.")
    parser.add_argument(
        "--dry-run", action="store_true", help="chunk and report; make no API calls"
    )
    parser.add_argument("--limit", type=int, default=None, help="process at most N notes")
    args = parser.parse_args(argv)

    notes = chunks_service.needing_embedding()
    if args.limit:
        notes = notes[: args.limit]

    if not notes:
        print("nothing to do — every transcript is embedded at the current version.")
        return 0

    if not args.dry_run and not embeddings.is_configured():
        print(
            "VOYAGE_API_KEY not configured — add it to backend/.env, or use --dry-run "
            "to see what would be chunked.",
            file=sys.stderr,
        )
        return 1

    total_chunks = 0
    skipped = 0
    for index, note in enumerate(notes, start=1):
        if args.dry_run:
            # Chunking is local; only `embed_note` calls the API, so a dry run
            # chunks here and stops.
            pieces = chunking.chunk_transcript(note["transcript"] or "")
            count = len(pieces)
        else:
            count = chunks_service.embed_note(note["id"]) or 0

        if count == 0:
            # Below the floor. `embed_note` stamped it with zero chunks — see
            # its docstring for why the stamp is load-bearing.
            skipped += 1
            print(f"[{index}/{len(notes)}] note {note['id']}: skipped (transcript too short)")
            continue

        total_chunks += count
        if args.dry_run:
            lengths = [len(p.content) for p in pieces]
            print(
                f"[{index}/{len(notes)}] note {note['id']}: {count} chunks, "
                f"{min(lengths)}–{max(lengths)} chars"
            )
        else:
            print(f"[{index}/{len(notes)}] note {note['id']}: {count} chunks embedded")

    print(
        f"\n{len(notes)} notes · {total_chunks} chunks · {skipped} skipped"
        + (" (dry run — nothing written)" if args.dry_run else "")
    )
    if not args.dry_run:
        print(chunks_service.stats())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

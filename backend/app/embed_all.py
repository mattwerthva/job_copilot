"""Chunk and embed every transcript.  OWNER: Phase C, Commit 5.

    uv run python -m app.embed_all --dry-run    # chunk only, no API calls
    uv run python -m app.embed_all

Idempotent and resumable: it processes notes whose `embedding_version` is null
or behind, stamps each one only after its chunks commit, and can be re-run after
an interruption to pick up precisely what is left. Same shape as
`app.extract_all`, and for the same reason — "what still needs processing?"
should be a query, not a progress file that can disagree with the database.

NOT A QUEUE. `next_steps.md` §4 asks when one is warranted: work slow enough to
break a request cycle, failure-prone enough to need retries, or bursty enough to
need smoothing. This is a one-shot pass over ~100 documents from a command a
human runs. The useful properties — idempotence and a processing-state column —
are here without one, and they are what makes a queue easy to add later.

BACK UP FIRST. This writes thousands of rows with no DDL, so `alembic/env.py`'s
automatic dump does not cover it.
"""

import argparse
import sys

from app.services import chunking, embeddings
from app.services import chunks as chunks_service

# Batching is by TOKENS, not by chunk count — see `embeddings.batch_by_tokens`.
# A count-based batch size is a proxy for what is actually rate-limited, and it
# is the proxy that broke the first run.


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
        pieces = chunking.chunk_transcript(note["transcript"] or "")
        if not pieces:
            # Below the floor: a test recording or an abandoned call. Its
            # SUMMARY still reaches every prompt, so nothing is lost except
            # noise in the index.
            #
            # STAMPED ANYWAY, with zero chunks. Skipping the stamp left these 29
            # notes queued forever: `needing_embedding` reported work that would
            # never be done, "nothing to do" could never print, and a reader
            # could not tell "29 notes need embedding" from "29 notes never
            # will". A resumability query that permanently over-reports is not
            # answering the question it exists to answer.
            #
            # Safe because the stamp carries the version: bump the chunking
            # version and these are re-evaluated with everything else.
            skipped += 1
            if not args.dry_run:
                chunks_service.replace_chunks(note["id"], note["opportunity_id"], [], [])
            print(f"[{index}/{len(notes)}] note {note['id']}: skipped (transcript too short)")
            continue

        total_chunks += len(pieces)
        if args.dry_run:
            lengths = [len(p.content) for p in pieces]
            print(
                f"[{index}/{len(notes)}] note {note['id']}: {len(pieces)} chunks, "
                f"{min(lengths)}–{max(lengths)} chars"
            )
            continue

        vectors: list[list[float]] = []
        for batch in embeddings.batch_by_tokens([p.content for p in pieces]):
            vectors.extend(embeddings.embed_documents(batch))

        chunks_service.replace_chunks(note["id"], note["opportunity_id"], pieces, vectors)
        print(f"[{index}/{len(notes)}] note {note['id']}: {len(pieces)} chunks embedded")

    print(
        f"\n{len(notes)} notes · {total_chunks} chunks · {skipped} skipped"
        + (" (dry run — nothing written)" if args.dry_run else "")
    )
    if not args.dry_run:
        print(chunks_service.stats())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Persist chunks and their embeddings.  OWNER: Phase C, Commit 5.

The service that owns `chunks` SQL. `chunking.py` decides where the boundaries
go and holds no I/O; this decides what is stored and when.

── idempotent and resumable, the same shape as extract_all ──────────────────
`notes.embedded_at` / `notes.embedding_version` make "what still needs
processing?" a query rather than a progress file that can disagree with the
database. The stamp is written per note, LAST, after that note's chunks commit —
so an interrupted run leaves precisely the remaining work behind and the next
run picks up exactly those notes.

`IS NULL OR <` rather than `<>`, deliberately: rolling a bad embedding version
BACK must not re-embed the corpus.

── re-chunking is wholesale, per note ───────────────────────────────────────
Chunks are derived. When the strategy changes, a note's old chunks are deleted
and replaced inside one transaction — there is no merge, because a chunk's
identity is its position under a strategy, and two strategies' chunks are not
comparable rows.
"""

from datetime import UTC, datetime

from app.config import get_settings
from app.db import query, query_one, transaction
from app.services import chunking, embeddings

#: "This note's chunks are missing or stale", over `notes` aliased `n`, with a
#: `%(embedding_version)s` parameter. ONE DEFINITION, two readers:
#: `needing_embedding` below (the CLI's work set) and `app.worker`'s embed
#: handler (what it derives tasks from). If they could disagree, `make embed`
#: and the worker would each think the other had finished.
STALE_PREDICATE = """
    coalesce(n.transcript, '') <> ''
    AND (
      n.embedding_version IS NULL
      OR n.embedding_version < %(embedding_version)s
      OR n.embedded_at IS NULL
      OR (n.source_updated_at IS NOT NULL AND n.source_updated_at > n.embedded_at)
    )
"""


def needing_embedding(version: int | None = None) -> list[dict]:
    """Notes whose chunks are missing or stale, in review order.

    THREE WAYS A NOTE GOES STALE, and the version stamp only sees two of them:

      1. never embedded            -> `embedding_version IS NULL`
      2. OUR strategy moved        -> `embedding_version < current`
      3. THE SOURCE'S text moved   -> `source_updated_at > embedded_at`

    (3) was missing, and it is the one that happens on its own. Granola
    regenerates a note's summary and transcript and the sync upsert refreshes
    `_EXTERNAL_OWNED_COLUMNS` — but nothing clears `embedding_version`, so the
    note kept a current stamp over chunks built from older text and no query in
    the system could find it. Measured on the live database 2026-09-14: 12 of
    112 transcript notes were in exactly this state, alongside 12 that had
    never been embedded at all. Half the stale corpus was invisible.

    Compared against `embedded_at` rather than tracked with a dirty flag
    because the timestamps are already written and cannot disagree with each
    other — the same argument the module docstring makes for a query over a
    progress file.

    STILL NOT COVERED, on purpose: a `force_refresh` re-ingest, which rewrites
    our columns while Granola's `updated_at` stays put. Nothing derived from
    the source's timestamps can see that, because from the source's point of
    view nothing happened. That is what bumping `embedding_version` is for, and
    it is the correct lever precisely because the change was ours.
    """
    current = version if version is not None else get_settings().embedding_version
    return query(
        f"""
        SELECT n.id, n.opportunity_id, n.transcript
        FROM notes n
        WHERE {STALE_PREDICATE}
        ORDER BY n.opportunity_id NULLS LAST, n.occurred_at ASC NULLS LAST, n.id ASC
        """,
        {"embedding_version": current},
    )


def embed_note(note_id: int) -> int | None:
    """Chunk, embed and store ONE note. Returns its chunk count; None if it is gone.

    THE UNIT OF WORK (`processing_pipeline.md` §7). This was the body of
    `embed_all.main()`'s loop, which meant nothing but that CLI could embed
    anything. Lifted out so the worker and the CLI make literally the same call.

    Reads the note fresh rather than taking the caller's copy: a worker may run
    this minutes after the task was derived, and the text it must embed is the
    text as it is now.

    BELOW THE FLOOR → STAMPED ANYWAY, with zero chunks. A test recording or an
    abandoned call; its SUMMARY still reaches every prompt, so nothing is lost
    but noise in the index. Skipping the stamp left 29 notes queued forever:
    `needing_embedding` reported work that would never be done, and a reader
    could not tell "29 notes need embedding" from "29 notes never will". The
    rule lives HERE, not in a driver, because a worker calling this directly
    would otherwise reintroduce exactly that bug. Safe because the stamp carries
    the version: bump the chunking version and these are re-evaluated.
    """
    note = query_one(
        "SELECT id, opportunity_id, transcript FROM notes WHERE id = %(id)s", {"id": note_id}
    )
    if note is None:
        return None

    pieces = chunking.chunk_transcript(note["transcript"] or "")
    vectors: list[list[float]] = []
    # Batching is by TOKENS, not by chunk count — see `embeddings.batch_by_tokens`.
    # A count-based batch size is a proxy for what is actually rate-limited, and
    # it is the proxy that broke the first run.
    for batch in embeddings.batch_by_tokens([p.content for p in pieces]):
        vectors.extend(embeddings.embed_documents(batch))

    return replace_chunks(note["id"], note["opportunity_id"], pieces, vectors)


def replace_chunks(
    note_id: int,
    opportunity_id: int | None,
    chunks: list[chunking.Chunk],
    vectors: list[list[float]],
    *,
    version: int | None = None,
) -> int:
    """Delete this note's chunks and write the new ones. One transaction.

    The note is stamped LAST, inside the same transaction, so a crash between
    the write and the stamp cannot leave a note that looks done and is not.
    """
    settings = get_settings()
    current = version if version is not None else settings.embedding_version

    with transaction() as conn:
        conn.execute("DELETE FROM chunks WHERE note_id = %(id)s", {"id": note_id})
        for chunk, vector in zip(chunks, vectors, strict=True):
            conn.execute(
                """
                INSERT INTO chunks
                    (note_id, opportunity_id, ordinal, content, overlap_turns,
                     embedding, embedding_model, embedding_version)
                VALUES (%(note)s, %(opp)s, %(ordinal)s, %(content)s, %(overlap)s,
                        %(embedding)s, %(model)s, %(version)s)
                """,
                {
                    "note": note_id,
                    "opp": opportunity_id,
                    "ordinal": chunk.ordinal,
                    "content": chunk.content,
                    "overlap": chunk.overlap_turns,
                    "embedding": embeddings.to_vector_literal(vector),
                    "model": settings.voyage_model,
                    "version": current,
                },
            )
        conn.execute(
            "UPDATE notes SET embedded_at = %(now)s, embedding_version = %(version)s "
            "WHERE id = %(id)s",
            {"now": datetime.now(UTC), "version": current, "id": note_id},
        )
    return len(chunks)


def stats() -> dict:
    rows = query(
        """
        SELECT count(*) AS chunks,
               count(DISTINCT note_id) AS notes,
               min(length(content)) AS min_chars,
               max(length(content)) AS max_chars,
               round(avg(length(content))) AS avg_chars,
               count(*) FILTER (WHERE embedding IS NULL) AS unembedded
        FROM chunks
        """
    )
    return rows[0] if rows else {}

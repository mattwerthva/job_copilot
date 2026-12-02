"""Tests for `app.services.chunks` and the embedding seam — Phase C, Commit 5.

No network: the Voyage client is injected. The properties asserted are the ones
that make a backfill safe to interrupt, and the one that stops a wrong-width
vector reaching Postgres.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest

from app import db
from app.services import chunking, embeddings
from app.services import chunks as chunks_service
from tests.conftest import TEST_DATABASE_URL


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    # voyage_min_request_interval=0 because the real default paces requests 21s
    # apart to clear Voyage's free tier. A suite that sleeps for that is a suite
    # that gets skipped.
    settings = Settings(database_url=TEST_DATABASE_URL, voyage_min_request_interval=0)
    monkeypatch.setattr(db, "get_settings", lambda: settings)
    monkeypatch.setattr(chunks_service, "get_settings", lambda: settings)
    monkeypatch.setattr(embeddings, "get_settings", lambda: settings)


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, status_changes, "
            "chunks, chat_threads, chat_messages, sync_state RESTART IDENTITY CASCADE"
        )
    yield


def _note(transcript: str, opportunity_id: int | None = None) -> dict:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, transcript, occurred_at) "
        "VALUES (%s, %s, %s, %s) RETURNING id, opportunity_id",
        (opportunity_id, "call", transcript, datetime(2026, 8, 1, tzinfo=UTC)),
    )
    assert row is not None
    return row


def _vectors(n: int) -> list[list[float]]:
    return [[0.1] * embeddings.EMBEDDING_DIM for _ in range(n)]


def _long_transcript() -> str:
    turn = "Them: " + "substantive content here. " * 11
    return "\n\n".join([turn] * 12)


# ── resumability ──────────────────────────────────────────────────────────────


def test_needing_embedding_finds_unstamped_notes() -> None:
    note = _note(_long_transcript())
    assert [n["id"] for n in chunks_service.needing_embedding()] == [note["id"]]


def test_a_stamped_note_is_not_reprocessed() -> None:
    """The stamp is written last, after the chunks commit, so this query is
    always exactly the remaining work."""
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)))

    assert chunks_service.needing_embedding() == []


def test_rolling_a_version_back_does_not_re_embed_the_corpus() -> None:
    """`IS NULL OR <`, deliberately not `<>` — the same rule extraction uses."""
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)), version=5)

    assert chunks_service.needing_embedding(version=3) == []
    assert [n["id"] for n in chunks_service.needing_embedding(version=6)] == [note["id"]]


def test_a_note_resynced_after_embedding_is_queued_again() -> None:
    """The stale-chunk bug: the source moved and the stamp could not say so.

    Granola regenerates a note; the sync upsert refreshes the Granola-owned
    columns including `transcript`. Nothing clears `embedding_version`, so
    before this check the note kept a CURRENT stamp over chunks built from
    older text — and no query in the system could find it. Measured on the live
    database 2026-09-14: 12 of 112 transcript notes were in that state.
    """
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)))
    assert chunks_service.needing_embedding() == []

    # Both timestamps pinned. `replace_chunks` stamps `embedded_at` with the
    # wall clock, so a test that only sets `source_updated_at` is comparing
    # against "now" and passes or fails depending on the hour it runs.
    db.execute(
        "UPDATE notes SET transcript = %s, embedded_at = %s, source_updated_at = %s WHERE id = %s",
        (
            _long_transcript() + "\n\nThem: and one more substantive thing was said.",
            datetime(2026, 9, 1, tzinfo=UTC),
            datetime(2026, 9, 5, tzinfo=UTC),
            note["id"],
        ),
    )

    assert [n["id"] for n in chunks_service.needing_embedding()] == [note["id"]]


def test_a_source_stamp_older_than_the_embedding_does_not_requeue() -> None:
    """The check is `>`, not "has a stamp at all".

    Every synced note carries `source_updated_at`, and most of them are older
    than the embedding that followed. Treating the column's presence as staleness
    would queue the entire corpus on every run and make the query useless.
    """
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)))
    db.execute(
        "UPDATE notes SET embedded_at = %s, source_updated_at = %s WHERE id = %s",
        (datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 8, 1, tzinfo=UTC), note["id"]),
    )

    assert chunks_service.needing_embedding() == []


def test_a_force_refresh_is_invisible_here_and_wants_a_version_bump() -> None:
    """The known limit, pinned so it is a decision rather than a surprise.

    `sync(force_refresh=True)` rewrites OUR columns while Granola's
    `updated_at` stays put — so nothing derived from the source's timestamps
    can see it, because from the source's point of view nothing happened. That
    is the case for ingesting a field late, and `embedding_version` is the
    correct lever precisely because the change was ours.
    """
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)), version=1)

    # A force-refresh rewrote the text without moving the source's stamp, which
    # stays older than the embedding exactly as it was before the re-ingest.
    db.execute(
        "UPDATE notes SET body = %s, embedded_at = %s, source_updated_at = %s WHERE id = %s",
        (
            "a pasted job description",
            datetime(2026, 9, 1, tzinfo=UTC),
            datetime(2026, 8, 1, tzinfo=UTC),
            note["id"],
        ),
    )
    assert chunks_service.needing_embedding(version=1) == []

    # The lever that does see it.
    assert [n["id"] for n in chunks_service.needing_embedding(version=2)] == [note["id"]]


def test_notes_without_a_transcript_are_never_queued() -> None:
    _note("")
    assert chunks_service.needing_embedding() == []


def test_a_below_floor_note_is_stamped_so_the_queue_empties() -> None:
    """A resumability query that permanently over-reports is not answering the
    question it exists to answer.

    29 real notes are below the chunking floor. Left unstamped they stayed
    queued forever: `needing_embedding` reported work that would never be done,
    "nothing to do" could never print, and a reader could not tell "29 notes
    need embedding" from "29 notes never will".
    """
    note = _note("too short to chunk")
    chunks_service.replace_chunks(note["id"], None, [], [])

    assert chunks_service.needing_embedding() == []
    assert db.query("SELECT id FROM chunks WHERE note_id = %s", (note["id"],)) == []


def test_embed_note_stamps_a_below_floor_note_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """THE TRAP IN THE LIFT (`013_processing_pipeline.md` §7). The stamp-anyway
    rule used to live in `embed_all`'s loop. A worker calls `embed_note`
    directly, so if the rule had stayed in the driver, the worker would leave
    every below-floor note owed forever — the 29-note bug, reintroduced."""
    monkeypatch.setattr(embeddings, "embed_documents", _no_call)
    note = _note("too short to chunk")

    assert chunks_service.embed_note(note["id"]) == 0
    assert chunks_service.needing_embedding() == []


def test_embed_note_chunks_embeds_and_stamps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embeddings, "embed_documents", lambda texts: _vectors(len(texts)))
    note = _note(_long_transcript())

    count = chunks_service.embed_note(note["id"])

    assert count == len(chunking.chunk_transcript(_long_transcript())) > 0
    assert len(db.query("SELECT id FROM chunks WHERE note_id = %s", (note["id"],))) == count
    assert chunks_service.needing_embedding() == []


def test_embed_note_on_a_deleted_note_is_a_no_op() -> None:
    assert chunks_service.embed_note(999_999) is None


def _no_call(texts):  # noqa: ANN001, ANN202
    raise AssertionError(f"embedded {len(texts)} texts for a note below the floor")


# ── re-chunking is wholesale ─────────────────────────────────────────────────


def test_re_chunking_replaces_rather_than_merges() -> None:
    """A chunk's identity is its position under a strategy, so two strategies'
    chunks are not comparable rows. Leaving the old ones would mix them."""
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)))
    first = db.query("SELECT id, ordinal FROM chunks ORDER BY ordinal")

    fewer = pieces[:1]
    chunks_service.replace_chunks(note["id"], None, fewer, _vectors(1))
    second = db.query("SELECT id, ordinal FROM chunks ORDER BY ordinal")

    assert len(first) > 1
    assert len(second) == 1
    assert second[0]["id"] not in {c["id"] for c in first}, "rows replaced, not updated"


def test_deleting_a_note_takes_its_chunks() -> None:
    """Chunks are derived; the note is the provenance."""
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)))

    db.execute("DELETE FROM notes WHERE id = %s", (note["id"],))
    assert db.query("SELECT id FROM chunks") == []


def test_the_stamp_and_the_chunks_land_together() -> None:
    """One transaction, so a crash cannot leave a note that looks done and is
    not."""
    note = _note(_long_transcript())
    pieces = chunking.chunk_transcript(_long_transcript())
    chunks_service.replace_chunks(note["id"], None, pieces, _vectors(len(pieces)))

    row = db.query_one(
        "SELECT embedded_at, embedding_version FROM notes WHERE id = %s", (note["id"],)
    )
    assert row is not None
    assert row["embedded_at"] is not None
    # Against the CONFIGURED version, not a literal. The point of this test is
    # that the stamp and the chunks commit together; pinning the number instead
    # made it fail on an unrelated `embedding_version` bump, which is a routine
    # operational lever rather than a change to what this asserts.
    assert row["embedding_version"] == chunks_service.get_settings().embedding_version
    assert len(db.query("SELECT id FROM chunks")) == len(pieces)


# ── the embedding seam ───────────────────────────────────────────────────────


class _FakeVoyage:
    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.calls: list[tuple[int, str]] = []

    def embed(self, texts, model, input_type):  # noqa: ANN001
        self.calls.append((len(texts), input_type))

        class Result:
            embeddings = [[0.0] * self.dim for _ in texts]

        return Result()


def test_documents_and_queries_use_different_input_types() -> None:
    """Asymmetric retrieval: a short question against a long passage is a
    different job, and the model embeds it differently. Two functions rather
    than one with a flag, because calling the wrong one is silent."""
    client = _FakeVoyage(embeddings.EMBEDDING_DIM)
    embeddings.embed_documents(["a passage"], client=client)
    embeddings.embed_query("a question", client=client)

    assert [t for _, t in client.calls] == ["document", "query"]


def test_a_wrong_width_vector_is_refused_here_not_at_postgres() -> None:
    """Storing it would surface as a dimension mismatch from the database,
    several steps away from the cause — a changed embedding model."""
    client = _FakeVoyage(512)
    with pytest.raises(RuntimeError, match="dimensions"):
        embeddings.embed_documents(["a passage"], client=client)


def test_embedding_nothing_makes_no_call() -> None:
    client = _FakeVoyage(embeddings.EMBEDDING_DIM)
    assert embeddings.embed_documents([], client=client) == []
    assert client.calls == []


def test_vector_literal_is_pgvector_shaped() -> None:
    assert embeddings.to_vector_literal([1.0, -0.5]) == "[1.0,-0.5]"


def test_batches_are_capped_by_tokens_not_by_count() -> None:
    """The bug that killed the first backfill.

    64 chunks of ~470 tokens is ~30K tokens in one call — three times the free
    tier's per-minute allowance, failing on the very first request. No batch
    size expressed in CHUNKS would have made that visible, because chunk lengths
    vary and a count is a proxy for the thing that is actually limited.
    """
    # ~470 tokens each at the measured 0.313 ratio.
    texts = ["x" * 1_500] * 10
    batches = embeddings.batch_by_tokens(texts, max_tokens=1_000)

    assert len(batches) > 1
    for batch in batches:
        estimated = sum(int(len(t) * 0.313) + 1 for t in batch)
        # One oversized text still gets its own batch rather than being dropped.
        assert estimated <= 1_000 or len(batch) == 1
    assert sum(len(b) for b in batches) == len(texts), "nothing is lost in batching"


def test_pacing_holds_requests_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retrying into a 3-requests-per-minute limit mostly sleeps; not exceeding
    it is cheaper. Asserted with a tiny interval so the suite stays fast."""
    import time

    slept: list[float] = []
    monkeypatch.setattr(embeddings.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(embeddings, "_last_request_at", time.monotonic())

    embeddings._pace(5.0)
    assert slept and 0 < slept[0] <= 5.0


def test_pacing_is_off_when_the_interval_is_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """A paid key must not crawl through a backfill."""
    slept: list[float] = []
    monkeypatch.setattr(embeddings.time, "sleep", lambda s: slept.append(s))
    embeddings._pace(0)
    assert slept == []


def test_transient_network_failures_are_retried_not_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rate limits are not the only transient failure.

    The second backfill attempt died at note 39 of 98 on a DNS resolution
    error, having already paced through half an hour of work. An hour-long run
    on a laptop WILL meet a wifi drop or a DNS hiccup, and throwing the run away
    for a blip that would clear in four seconds is the wrong trade.
    """
    import voyageai.error as errors

    monkeypatch.setattr(embeddings.time, "sleep", lambda _s: None)
    attempts = {"n": 0}

    class Flaky:
        def embed(self, texts, model, input_type):  # noqa: ANN001
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise errors.APIConnectionError("dns went away")

            class Result:
                embeddings = [[0.0] * embeddings_dim for _ in texts]

            return Result()

    embeddings_dim = embeddings.EMBEDDING_DIM
    vectors = embeddings.embed_documents(["a passage"], client=Flaky())

    assert attempts["n"] == 2, "retried once, then succeeded"
    assert len(vectors) == 1


def test_an_auth_failure_is_surfaced_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retrying a bad key six times with backoff turns a clear error message
    into a two-minute wait for the same clear error message."""
    import voyageai.error as errors

    monkeypatch.setattr(embeddings.time, "sleep", lambda _s: None)
    attempts = {"n": 0}

    class BadKey:
        def embed(self, texts, model, input_type):  # noqa: ANN001
            attempts["n"] += 1
            raise errors.AuthenticationError("bad key")

    with pytest.raises(errors.AuthenticationError):
        embeddings.embed_documents(["a passage"], client=BadKey())
    assert attempts["n"] == 1, "not retried"

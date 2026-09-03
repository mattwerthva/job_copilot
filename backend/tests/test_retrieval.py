"""Tests for `app.services.retrieval` — Phase C, Commit 6.

Runs against a seeded fixture index in the test database: chunks are inserted
with hand-written vectors, so "nearest" is arithmetic rather than a model's
opinion and the assertions are about the QUERY, not about embedding quality.

No network — the query embedding is injected.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest

from app import db
from app.services import embeddings, retrieval
from app.services.chat import ChatScope
from tests.conftest import TEST_DATABASE_URL

DIM = embeddings.EMBEDDING_DIM


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, status_changes, "
            "chunks, chat_threads, chat_messages, sync_state RESTART IDENTITY CASCADE"
        )
    yield


class _FakeVoyage:
    """Returns a fixed query vector, so nearest-ness is decided by the fixtures."""

    def __init__(self, vector: list[float]) -> None:
        self.vector = vector

    def embed(self, texts, model, input_type):  # noqa: ANN001
        class Result:
            embeddings = [self.vector for _ in texts]

        return Result()


def _axis(index: int) -> list[float]:
    """A unit vector along one axis — orthogonal to every other axis, so
    similarity is 1.0 for a match and 0.0 for anything else."""
    vector = [0.0] * DIM
    vector[index] = 1.0
    return vector


def _opportunity(name: str) -> int:
    company = db.execute("INSERT INTO companies (name) VALUES (%s) RETURNING id", (name,))
    assert company is not None
    row = db.execute(
        "INSERT INTO opportunities (company_id) VALUES (%s) RETURNING id", (company["id"],)
    )
    assert row is not None
    return row["id"]


def _note(opportunity_id: int | None) -> int:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, transcript, occurred_at) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (opportunity_id, "call", "t", datetime(2026, 8, 1, tzinfo=UTC)),
    )
    assert row is not None
    return row["id"]


def _chunk(note_id: int, opportunity_id: int | None, content: str, axis: int, ordinal: int = 0):
    db.execute(
        "INSERT INTO chunks (note_id, opportunity_id, ordinal, content, embedding) "
        "VALUES (%s, %s, %s, %s, %s)",
        (note_id, opportunity_id, ordinal, content, embeddings.to_vector_literal(_axis(axis))),
    )


def test_nearest_chunk_comes_back_first() -> None:
    opp = _opportunity("Acme")
    note = _note(opp)
    _chunk(note, opp, "about kafka", axis=0, ordinal=0)
    _chunk(note, opp, "about lunch", axis=1, ordinal=1)

    hits = retrieval.retrieve("kafka?", k=2, client=_FakeVoyage(_axis(0)))
    assert [h.content for h in hits] == ["about kafka", "about lunch"]
    assert hits[0].similarity == pytest.approx(1.0)
    assert hits[1].similarity == pytest.approx(0.0, abs=1e-6)


def test_scope_narrows_before_the_search_not_after() -> None:
    """A POST-filter would take the k nearest in the whole corpus and then throw
    most away, returning fewer than k — or none — for a narrow scope. Narrowing
    first means k results that are the k nearest WITHIN the scope."""
    wanted = _opportunity("Acme")
    other = _opportunity("Globex")
    wanted_note, other_note = _note(wanted), _note(other)

    # The three best matches all belong to the WRONG opportunity.
    for i in range(3):
        _chunk(other_note, other, f"other {i}", axis=0, ordinal=i)
    _chunk(wanted_note, wanted, "in scope", axis=1)

    hits = retrieval.retrieve(
        "q", k=3, scope=ChatScope(opportunity_ids=(wanted,)), client=_FakeVoyage(_axis(0))
    )
    assert [h.content for h in hits] == ["in scope"], "post-filtering would have returned nothing"


def test_scope_is_a_union_here_too() -> None:
    """The same ChatScope the chat thread stores, meaning the same thing — a
    scoped thread and a scoped search cannot disagree about what they see."""
    opp = _opportunity("Acme")
    attached, loose = _note(opp), _note(None)
    _chunk(attached, opp, "attached chunk", axis=0)
    _chunk(loose, None, "loose chunk", axis=0)

    hits = retrieval.retrieve(
        "q",
        k=5,
        scope=ChatScope(opportunity_ids=(opp,), note_ids=(loose,)),
        client=_FakeVoyage(_axis(0)),
    )
    assert {h.content for h in hits} == {"attached chunk", "loose chunk"}


def test_unembedded_chunks_are_never_returned() -> None:
    """A half-finished backfill must not silently narrow the index."""
    opp = _opportunity("Acme")
    note = _note(opp)
    db.execute(
        "INSERT INTO chunks (note_id, opportunity_id, ordinal, content) VALUES (%s, %s, %s, %s)",
        (note, opp, 0, "not embedded yet"),
    )
    assert retrieval.retrieve("q", client=_FakeVoyage(_axis(0))) == []


def test_k_is_respected() -> None:
    opp = _opportunity("Acme")
    note = _note(opp)
    for i in range(8):
        _chunk(note, opp, f"chunk {i}", axis=0, ordinal=i)

    assert len(retrieval.retrieve("q", k=3, client=_FakeVoyage(_axis(0)))) == 3


def test_render_labels_every_excerpt_with_its_note() -> None:
    """Not decoration: the answer must cite the note, and groundedness is
    checked against this exact rendering. A chunk the model cannot attribute is
    a chunk it cannot cite."""
    chunk = retrieval.RetrievedChunk(
        id=1, note_id=42, opportunity_id=7, content="x", similarity=0.9
    )
    rendered = retrieval.render([chunk])
    assert "[note 42]" in rendered
    assert "0.900" in rendered


def test_render_says_so_when_nothing_matched() -> None:
    assert "no relevant excerpts" in retrieval.render([])

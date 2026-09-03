"""Tests for `app.services.chunking` — Phase C, Commit 5.

Pure functions, so no database and no network. These assert the three
properties the measured corpus forced, not just "it splits text".
"""

from app.services import chunking


def _turns(*turns: str) -> str:
    return "\n\n".join(turns)


def test_short_transcripts_are_skipped_entirely() -> None:
    """30 of 100 transcripts are under 1,000 chars — test recordings and
    abandoned calls. Their summaries stay in context; only the noise is kept
    out of the index."""
    assert chunking.chunk_transcript("Them: Test test.") == []


def test_tiny_turns_do_not_become_their_own_chunks() -> None:
    """The median turn is 90 chars and a third are under 40. Embedding "Yeah,
    exactly." produces a vector that matches everything and means nothing."""
    transcript = _turns(*["Them: Yeah.", "Me: Right.", "Them: Sure."] * 40)
    chunks = chunking.chunk_transcript(transcript)

    assert chunks, "the transcript is long enough overall to be chunked"
    assert all(len(c.content) > 100 for c in chunks), "tiny turns were packed, not isolated"


def test_an_enormous_turn_is_split_on_sentence_boundaries() -> None:
    """One real turn runs to 30,326 chars — larger than most whole notes.
    Embedded whole it is one vector standing for twenty minutes of speech."""
    monologue = "Them: " + " ".join(f"This is sentence number {i}." for i in range(400))
    assert len(monologue) > chunking.MAX_CHARS * 3

    chunks = chunking.chunk_transcript(monologue)
    assert len(chunks) > 1
    assert all(len(c.content) <= chunking.MAX_CHARS + 200 for c in chunks)
    # Split on sentences, so no chunk ends mid-word.
    assert all(not c.content.endswith("senten") for c in chunks)


def test_a_question_stays_with_its_answer_across_a_boundary() -> None:
    """THE corpus-specific decision.

    In an interview transcript the question and the answer are adjacent turns by
    different speakers. Without overlap the chunk holding the number does not
    contain the word "compensation", so a query about compensation never
    retrieves it.
    """
    filler = ["Them: " + "context sentence. " * 20] * 3
    question = "Me: What is the compensation range for this particular role?"
    answer = "Them: " + "The band is one ninety to two ten depending on level. " * 5

    chunks = chunking.chunk_transcript(_turns(*filler, question, answer))

    holding_the_answer = [c for c in chunks if "one ninety to two ten" in c.content]
    assert holding_the_answer, "the answer landed somewhere"
    assert any("compensation range" in c.content for c in holding_the_answer), (
        "the answer chunk must carry the question turn — this is what overlap is for"
    )


def test_a_bare_acknowledgement_is_not_carried_as_overlap() -> None:
    """Carrying "Right." forward wastes the slot that should hold the previous
    speaker's question."""
    long_turn = "Them: " + "substantive content here. " * 60
    chunks = chunking.chunk_transcript(_turns(long_turn, "Me: Right.", long_turn))

    for chunk in chunks:
        assert not chunk.content.startswith("Me: Right."), "an ack must not lead a chunk"


def test_overlap_is_recorded_not_inferred() -> None:
    """Recorded so a retrieval failure can be traced back to the setting that
    caused it, rather than reverse-engineered from chunk text.

    Turns here are ~300 chars, which is the corpus's actual shape (mean 331,
    p95 1,230) rather than a convenient one.
    """
    turn = "Them: " + "substantive content here. " * 11
    chunks = chunking.chunk_transcript(_turns(*[turn] * 12))

    assert len(chunks) > 1
    assert chunks[0].overlap_turns == 0, "the first chunk carries nothing"
    assert any(c.overlap_turns == 1 for c in chunks[1:])


def test_overlap_never_breaks_the_size_bound() -> None:
    """Overlap is a nicety; the size bound is the contract.

    Left unguarded, carrying a turn forward from a chunk of MAX_CHARS and then
    adding the next produces a chunk of 2x MAX — the overlap rule defeating the
    size limit it sits next to. Found by the oversized-turn test, so it is
    pinned separately.
    """
    monologue = "Them: " + " ".join(f"This is sentence number {i}." for i in range(400))
    chunks = chunking.chunk_transcript(monologue)
    assert all(len(c.content) <= chunking.MAX_CHARS + 200 for c in chunks)


def test_ordinals_are_dense_and_ordered() -> None:
    long_turn = "Them: " + "substantive content here. " * 60
    chunks = chunking.chunk_transcript(_turns(*[long_turn] * 5))
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))


def test_speaker_labels_survive_into_the_chunk() -> None:
    """Attribution is all Granola gives us — the API carries no names — so
    dropping the labels would lose who said what."""
    long_turn = "Them: " + "substantive content here. " * 60
    chunks = chunking.chunk_transcript(_turns(long_turn, "Me: And what about the team size here?"))
    assert any("Me:" in c.content for c in chunks)
    assert any("Them:" in c.content for c in chunks)

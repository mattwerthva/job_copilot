"""Split transcripts into embeddable chunks.  OWNER: Phase C, Commit 5.

Pure: no I/O, no database, no model. Everything here is a function of a string,
which is what lets the strategy be tuned against fixtures instead of against a
bill.

── the obvious strategy is wrong, and the corpus says so ────────────────────
`next_steps.md` §3 recommended turn-boundary splits: "the stored `Me:` /
`Them:` format already gives natural boundaries". Measured against the real
corpus on 2026-09-02, ONE CHUNK PER TURN FAILS IN BOTH DIRECTIONS AT ONCE:

    4,009 turns    avg 331 chars    MEDIAN 90    p95 1,230    MAX 30,326
    1,272 of them under 40 chars

The median turn is 90 characters. Nearly a third are under 40 — "Yeah,
exactly." — and embedding those produces vectors that match everything and mean
nothing. Meanwhile one turn runs to 30,326 characters, larger than most whole
notes in the corpus. A strategy cannot be right when its unit is simultaneously
too small in the common case and too large in the tail.

So: PACK turns toward a target, SPLIT the oversized ones, OVERLAP by one turn.

── the overlap is the corpus-specific decision ──────────────────────────────
In an interview transcript the QUESTION and its ANSWER are adjacent turns by
different speakers. Chunked without overlap, "what's the comp range?" and the
number can land either side of a boundary — and the chunk holding the number
will not match a query about compensation, because the word never appears in
it. One turn of carry-over is the minimum that keeps a question with its answer.

That is also the tripwire in the question set: for "who asked about Kafka",
check whether the retrieved chunk contains the QUESTION turn or only the answer.
If only the answer, this number is too small.

── how we will know this was wrong ──────────────────────────────────────────
Five checks, in `phase_c_plan.md` Commit 5. The one that makes a failure
attributable is recording NOTE-LEVEL and SPAN-LEVEL hits separately: the right
note retrieved but not the chunk holding the answer means CHUNKING is wrong; no
chunk from the right note at all means EMBEDDING or the query is. One number
cannot tell those apart — the same reason Phase B had to split `dropped` from
`skipped`.
"""

import re
from dataclasses import dataclass

#: Target chunk size. Measured: ~951 chunks corpus-wide at this width — large
#: enough to carry a complete exchange, small enough that the vector is not a
#: blurry average of several topics.
TARGET_CHARS = 1_500

#: Above this a chunk is split even mid-turn. A 30K-char monologue embedded
#: whole is one vector standing for twenty minutes of speech.
MAX_CHARS = 2_000

#: Transcripts shorter than this are skipped entirely. 30 of 100 transcripts are
#: under 1,000 chars — test recordings and abandoned calls ("Test test." is 14
#: characters). Their SUMMARIES stay in context regardless, so nothing is lost
#: except noise in the index.
MIN_TRANSCRIPT_CHARS = 500

#: Turns shorter than this are packed but never START a chunk. "Right." as the
#: opening line of a chunk wastes the overlap slot that should be carrying the
#: previous speaker's question.
MIN_LEAD_TURN_CHARS = 40

#: A trailing chunk smaller than this is merged back into its predecessor
#: rather than stored. Packing naturally leaves a remainder, and a 60-character
#: tail chunk is the same "vector that matches everything" problem the tiny-turn
#: floor exists to prevent — arriving through the back door instead of the
#: front. Merging can push one chunk over TARGET_CHARS, which is the cheaper
#: error: slightly-too-large is a blurrier vector, too-small is a meaningless
#: one.
MIN_TAIL_CHARS = 200

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    """One embeddable span, and where it came from."""

    ordinal: int
    content: str
    #: How many turns this chunk carries from the previous one. Recorded rather
    #: than inferred so a retrieval failure can be traced back to the overlap
    #: setting that caused it.
    overlap_turns: int


def split_turns(transcript: str) -> list[str]:
    """Blank-line-separated speaker turns, empties dropped.

    The stored format is merged speaker turns with timestamps dropped, so a
    blank line is a real boundary rather than a formatting accident.
    """
    return [turn.strip() for turn in transcript.split("\n\n") if turn.strip()]


def _split_on_words(text: str) -> list[str]:
    """Last resort: bound the size, cutting between words.

    Reached only when a single "sentence" is itself over the cap, which in a
    transcript means a long run of speech the transcriber gave no punctuation.
    Measured on the real corpus BEFORE this existed: 5 chunks of 1,126 exceeded
    the cap and the largest was 5,028 characters — two and a half times the
    bound, and a vector standing for a wall of unpunctuated speech.

    Word boundaries rather than a raw slice: a chunk ending mid-word embeds
    slightly worse and reads much worse when it is quoted back as evidence.
    """
    pieces: list[str] = []
    current = ""
    for word in text.split():
        if current and len(current) + len(word) + 1 > MAX_CHARS:
            pieces.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        pieces.append(current)
    return pieces


def _split_oversized(turn: str) -> list[str]:
    """Break one enormous turn into pieces that respect the cap.

    Sentences first — a cut mid-sentence produces a fragment that embeds as
    neither of the ideas it straddles. Words only where sentences are not
    enough, because the cap is a contract and "rare" is not "never": the corpus
    proved that the sentence-only version left 5 chunks over it.
    """
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE.split(turn):
        if current and len(current) + len(sentence) + 1 > MAX_CHARS:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)

    bounded: list[str] = []
    for piece in pieces:
        bounded.extend(_split_on_words(piece) if len(piece) > MAX_CHARS else [piece])
    return bounded


def chunk_transcript(transcript: str) -> list[Chunk]:
    """Pack turns into chunks, with one turn of overlap between neighbours."""
    if len(transcript) < MIN_TRANSCRIPT_CHARS:
        return []

    turns: list[str] = []
    for turn in split_turns(transcript):
        turns.extend(_split_oversized(turn) if len(turn) > MAX_CHARS else [turn])

    chunks: list[Chunk] = []
    current: list[str] = []
    overlap = 0

    def flush() -> None:
        nonlocal current, overlap
        if current:
            chunks.append(
                Chunk(ordinal=len(chunks), content="\n\n".join(current), overlap_turns=overlap)
            )

    for turn in turns:
        prospective = sum(len(t) + 2 for t in current) + len(turn)
        if current and prospective > TARGET_CHARS:
            previous = current[-1]
            flush()
            # Carry the last turn forward — unless it is a bare acknowledgement
            # (which would waste the slot that should hold the previous
            # speaker's question), or unless carrying it would push the new
            # chunk past MAX_CHARS.
            #
            # THE SECOND CONDITION IS NOT DEFENSIVE. With a long monologue split
            # into MAX_CHARS pieces, carrying one piece forward and then adding
            # the next produces a chunk of 2 x MAX — so the overlap rule, left
            # unguarded, defeats the size limit it sits next to. Overlap is a
            # nicety; the size bound is the contract.
            carry: list[str] = []
            if len(previous) >= MIN_LEAD_TURN_CHARS and len(previous) + len(turn) + 2 <= MAX_CHARS:
                carry = [previous]
            current = [*carry, turn]
            overlap = len(carry)
        else:
            current.append(turn)
    flush()

    return _absorb_stubs(chunks)


def _absorb_stubs(chunks: list[Chunk]) -> list[Chunk]:
    """Fold undersized chunks into the neighbour before them.

    Packing leaves a remainder, and splitting an oversized turn can leave one
    mid-note too — measured at 8 of 1,126 on the real corpus, which is small but
    is the exact "vector that matches everything" problem the tiny-turn floor
    exists to prevent, arriving through the back door.

    Merging can push a chunk slightly over TARGET_CHARS, which is the cheaper
    error: slightly-too-large is a blurrier vector, too-small is a meaningless
    one. It is refused only where the result would break the hard cap.
    """
    merged: list[Chunk] = []
    for chunk in chunks:
        if (
            merged
            and len(chunk.content) < MIN_TAIL_CHARS
            and len(merged[-1].content) + len(chunk.content) + 2 <= MAX_CHARS + MIN_TAIL_CHARS
        ):
            previous = merged[-1]
            merged[-1] = Chunk(
                ordinal=previous.ordinal,
                content=f"{previous.content}\n\n{chunk.content}",
                overlap_turns=previous.overlap_turns,
            )
            continue
        merged.append(Chunk(len(merged), chunk.content, chunk.overlap_turns))
    return merged

"""Vector search over transcript chunks.  OWNER: Phase C, Commit 6.

THE SWAPPABLE SEAM. Today this is raw: embed the query, order by pgvector's
cosine distance, take k. Phase D re-implements the same signature on LangChain,
and the evaluation harness holds a `Retriever` rather than this function — so
the comparison that is the entire point of Phase D is a join over runs rather
than a rewrite.

Building it raw first is deliberate (`next_steps.md` §6). Afterwards you can say
exactly what the framework abstracts — the retriever/vectorstore glue — and what
it does not: the chunking strategy, which is still a judgment call and which the
corpus already proved the obvious version of wrong.

── scope is a pre-filter, not a post-filter ─────────────────────────────────
`scope` is the SAME `ChatScope` a chat thread stores, so a scoped thread and a
scoped search cannot disagree about what they are looking at. Applied in the
WHERE clause, before the ordering: post-filtering would take the k nearest
chunks in the whole corpus and then throw most of them away, returning fewer
than k — or none — for a narrow scope. Narrowing first means k results that are
the k nearest WITHIN the scope, which is what was asked for.

── the retrieval arm is a hybrid, and saying so keeps it honest ─────────────
Summaries are not embedded: all 101 fit in context at 82K tokens, so retrieval's
job is the transcripts, which do not. The arm being measured is therefore
"all summaries in context, transcript chunks retrieved" — the strongest honest
form of RAG on this corpus. Stating it here stops the comparison from quietly
testing a weaker one.
"""

from dataclasses import dataclass
from typing import Protocol

from app.db import query
from app.services import embeddings
from app.services.chat import ChatScope

#: How many chunks a query returns by default.
#:
#: FIVE, ON EVIDENCE, measured 2026-09-03 before either arm was run: recall@10
#: was IDENTICAL to recall@5 across all 13 questions carrying an expected
#: source — nothing new arrives between rank 5 and rank 10, so k=10 was paying
#: for context that never changed an answer.
#:
#: Tuning k here is legitimate and worth saying why: k is a system parameter and
#: recall is a metric the plan registered in advance (§4). Choosing it on
#: pre-registered recall BEFORE any generation ran is different in kind from
#: choosing a quality bar after seeing quality results, which §4 forbids.
#:
#: ~5 chunks is ~2,350 tokens against the 82K of summaries that ride along
#: regardless — retrieval is the small half of the retrieval arm's context,
#: which is easy to forget when reading the cost numbers.
DEFAULT_K = 5


@dataclass(frozen=True)
class RetrievedChunk:
    id: int
    note_id: int
    opportunity_id: int | None
    content: str
    #: Cosine similarity in [-1, 1]; higher is closer. Reported so a retrieval
    #: failure can be read as "nothing was close" versus "the wrong thing was
    #: closest", which are different problems.
    similarity: float


class Retriever(Protocol):
    """What the evaluation harness holds, and what Phase D re-implements.

    One method, so a LangChain-backed version is a drop-in and the harness
    changes not at all. If Phase D needs this signature widened, widen it HERE
    and re-run Phase C's arm — a comparison across two different interfaces is
    not a comparison.
    """

    def __call__(
        self, query_text: str, k: int = DEFAULT_K, scope: ChatScope | None = None
    ) -> list[RetrievedChunk]: ...


def retrieve(
    query_text: str,
    k: int = DEFAULT_K,
    scope: ChatScope | None = None,
    *,
    client=None,
) -> list[RetrievedChunk]:
    """The k chunks nearest `query_text`, optionally narrowed to a scope."""
    vector = embeddings.embed_query(query_text, client=client)
    literal = embeddings.to_vector_literal(vector)

    scope = scope or ChatScope()
    if scope.is_global:
        where = "c.embedding IS NOT NULL"
        params: dict = {}
    else:
        # A union, exactly as the scope means it everywhere else.
        where = (
            "c.embedding IS NOT NULL "
            "AND (c.opportunity_id = ANY(%(opps)s) OR c.note_id = ANY(%(notes)s))"
        )
        params = {
            "opps": list(scope.opportunity_ids),
            "notes": list(scope.note_ids),
        }

    rows = query(
        f"""
        SELECT c.id, c.note_id, c.opportunity_id, c.content,
               1 - (c.embedding <=> %(vector)s::vector) AS similarity
        FROM chunks c
        WHERE {where}
        ORDER BY c.embedding <=> %(vector)s::vector
        LIMIT %(k)s
        """,
        {"vector": literal, "k": k, **params},
    )
    return [
        RetrievedChunk(
            id=row["id"],
            note_id=row["note_id"],
            opportunity_id=row["opportunity_id"],
            content=row["content"],
            similarity=float(row["similarity"]),
        )
        for row in rows
    ]


def render(chunks: list[RetrievedChunk]) -> str:
    """Retrieved chunks as prompt text, each labelled with its note.

    The note id is not decoration: the answer is required to cite it, and
    groundedness is checked against this exact rendering. A chunk the model
    cannot attribute is a chunk it cannot cite.
    """
    if not chunks:
        return "(no relevant excerpts found)"
    return "\n\n".join(
        f"### [note {c.note_id}] excerpt (similarity {c.similarity:.3f})\n{c.content}"
        for c in chunks
    )

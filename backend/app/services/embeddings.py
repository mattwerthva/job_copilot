"""The embedding provider — one seam.  OWNER: Phase C, Commit 5.

An embedding turns text into a fixed-length vector of floats such that texts
with similar MEANING land near each other. That is what makes semantic search
work: embed the query, find the stored chunks whose vectors are closest. Keyword
search cannot do this — it needs the words to match; embeddings match the idea.

Voyage, following `job_copilot_legacy` and Anthropic's recommended partner.
Anthropic does not serve an embeddings API, so this is the one place in the app
that talks to a second vendor — which is precisely why it is a seam with one
function on each side rather than an SDK call inlined into the retriever.

── the constraint that decides the migration ────────────────────────────────
A query and a document must be embedded by the SAME model to be comparable, AND
the model's output width must equal `chunks.embedding`'s. So changing the model
is a new migration plus a full re-embed, never a config change. This module
ASSERTS the returned width rather than trusting it: storing a wrong-width vector
fails at the database with a message about dimensions, several steps away from
the cause.

── document vs query is not decoration ──────────────────────────────────────
Voyage takes an `input_type` hint, and using it improves ASYMMETRIC retrieval —
a short question matched against a long passage. Those are genuinely different
jobs and the model embeds them differently. Hence two public functions rather
than one with a flag: it is easier to call the right one than to remember the
flag, and calling the wrong one is silent.
"""

import time
from functools import lru_cache

from app.config import get_settings

#: Must equal the `vector(N)` width in migration 0009. Asserted, not assumed.
EMBEDDING_DIM = 1024

#: Voyage rate-limits, and a burst of retrieval calls should slow down and
#: recover rather than crash the request. Same shape as the legacy client.
_MAX_ATTEMPTS = 5
_INITIAL_BACKOFF_SECONDS = 2.0


class EmbeddingsNotConfigured(RuntimeError):
    """Raised when an embedding call is attempted without a Voyage key."""


def is_configured() -> bool:
    return bool(get_settings().voyage_api_key)


@lru_cache
def _client():
    import voyageai  # lazy: only imported when actually embedding

    settings = get_settings()
    if not settings.voyage_api_key:
        raise EmbeddingsNotConfigured(
            "VOYAGE_API_KEY not configured — add it to backend/.env. "
            "Embedding is Phase C Commit 5; nothing else in the app needs it."
        )
    return voyageai.Client(api_key=settings.voyage_api_key)


def _embed(texts: list[str], input_type: str, client=None) -> list[list[float]]:
    if not texts:
        return []

    import voyageai

    settings = get_settings()
    delay = _INITIAL_BACKOFF_SECONDS
    for attempt in range(_MAX_ATTEMPTS):
        try:
            result = (client or _client()).embed(
                texts, model=settings.voyage_model, input_type=input_type
            )
            break
        except voyageai.error.RateLimitError:
            if attempt == _MAX_ATTEMPTS - 1:
                raise
            time.sleep(delay)
            delay *= 2
    else:  # pragma: no cover — the loop either breaks or raises
        raise RuntimeError("unreachable")

    vectors = result.embeddings
    for vector in vectors:
        if len(vector) != EMBEDDING_DIM:
            # Loud and here, rather than as a dimension mismatch from Postgres
            # several steps downstream.
            raise RuntimeError(
                f"{settings.voyage_model} returned {len(vector)} dimensions, but "
                f"chunks.embedding is vector({EMBEDDING_DIM}). Changing the embedding "
                "model needs a migration and a full re-embed — see migration 0009."
            )
    return vectors


def embed_documents(texts: list[str], client=None) -> list[list[float]]:
    """Embed passages for storage."""
    return _embed(texts, "document", client=client)


def embed_query(text: str, client=None) -> list[float]:
    """Embed one search query. See the module docstring on why this is separate."""
    return _embed([text], "query", client=client)[0]


def to_vector_literal(vector: list[float]) -> str:
    """pgvector's text input format.

    psycopg has no adapter for `vector` without the extra package, and the
    literal is trivial — one fewer dependency for one line of formatting.
    """
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"

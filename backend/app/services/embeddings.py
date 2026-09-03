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

#: Voyage rate-limits, and a burst of calls should slow down and recover rather
#: than crash. Backoff reaches ~60s on purpose: the limits are PER MINUTE, so a
#: schedule that gives up after 30 seconds gives up before the window it is
#: waiting for has even reset. Measured the hard way — a backfill died on
#: 2026-09-03 with 2 of 100 notes done because the old 2/4/8/16 schedule topped
#: out inside the minute it needed to wait through.
_MAX_ATTEMPTS = 6
_INITIAL_BACKOFF_SECONDS = 4.0
_MAX_BACKOFF_SECONDS = 75.0

#: Wall-clock of the last request, for the pacing below. Module-level because
#: the limit is per API key, not per caller.
_last_request_at = 0.0


@lru_cache
def _retryable() -> tuple[type[Exception], ...]:
    """Failures worth waiting out, as opposed to failures worth surfacing.

    Resolved lazily and cached so importing this module never imports voyageai —
    the whole app boots without an embedding key, same rule as the Granola and
    Anthropic clients.

    RATE LIMITS ARE NOT THE ONLY TRANSIENT FAILURE, which the second backfill
    attempt proved: it died at note 39 of 98 on a DNS resolution error, having
    already paced its way through half an hour of work. A backfill that takes an
    hour on a laptop WILL meet a wifi drop, a sleep, or a DNS hiccup — treating
    only rate limits as retryable throws the whole run away for a blip that
    would have cleared in four seconds.

    Auth and malformed-request errors are deliberately NOT here. Retrying a bad
    key six times with backoff turns a clear error message into a two-minute
    wait for the same clear error message.
    """
    import voyageai.error as errors

    return (
        errors.RateLimitError,
        errors.APIConnectionError,
        errors.ServiceUnavailableError,
        errors.ServerError,
    )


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


def _pace(interval: float) -> None:
    """Hold requests at least `interval` apart.

    THE FREE TIER IS 3 REQUESTS PER MINUTE AND 10K TOKENS PER MINUTE until a
    payment method is on file. Retrying into a limit that low mostly sleeps, so
    it is cheaper to simply not exceed it: one request every ~21 seconds clears
    3 RPM with margin.

    Set `voyage_min_request_interval=0` once the account has standard limits —
    otherwise a paid key crawls through a backfill for no reason.
    """
    global _last_request_at
    if interval <= 0:
        return
    wait = interval - (time.monotonic() - _last_request_at)
    if wait > 0:
        time.sleep(wait)
    _last_request_at = time.monotonic()


def _embed(texts: list[str], input_type: str, client=None) -> list[list[float]]:
    if not texts:
        return []

    settings = get_settings()
    delay = _INITIAL_BACKOFF_SECONDS
    for attempt in range(_MAX_ATTEMPTS):
        try:
            _pace(settings.voyage_min_request_interval)
            result = (client or _client()).embed(
                texts, model=settings.voyage_model, input_type=input_type
            )
            break
        except _retryable():
            if attempt == _MAX_ATTEMPTS - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, _MAX_BACKOFF_SECONDS)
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


def batch_by_tokens(texts: list[str], max_tokens: int | None = None) -> list[list[str]]:
    """Group texts into requests that stay under a per-request token ceiling.

    BY TOKENS, NOT BY COUNT, and the difference is what broke the first
    backfill: 64 chunks of ~470 tokens is ~30K tokens in one call, three times
    the free tier's 10K-per-minute allowance — so the very first request failed
    and no batch size expressed in *chunks* would have made that visible.
    Chunk lengths vary, so a count is a proxy for the thing that is actually
    limited and a bad one.
    """
    ceiling = max_tokens if max_tokens is not None else get_settings().voyage_max_tokens_per_request
    batches: list[list[str]] = []
    current: list[str] = []
    budget = 0

    for text in texts:
        cost = int(len(text) * 0.313) + 1  # the measured ratio for this corpus
        if current and budget + cost > ceiling:
            batches.append(current)
            current, budget = [], 0
        current.append(text)
        budget += cost
    if current:
        batches.append(current)
    return batches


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

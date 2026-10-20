"""Thin seam over the Anthropic SDK.  OWNER: Phase B, Commit 1.

Everything about *how* a request is made lives here; everything about *what* to
ask for lives in `app/services/extract.py`. Same split as
`granola_client.py` / `services/granola.py`, and for the same reason: the
service can then be tested without a client at all, and this file is the single
place a model, an effort level, or a token cap changes.

Live calls gate on `anthropic_configured` — a missing key raises rather than
guessing, because a silent no-op extraction looks exactly like "this note said
nothing", which is the one wrong answer that costs a human their trust in the
feature.

TESTS NEVER REACH THE NETWORK. They inject an `httpx2.MockTransport` through
`http_client=` and get the real SDK parsing a canned wire response — the same
rule `services/granola.py` and `services/jd.py` follow, and stronger than
stubbing this module out, because it keeps our Pydantic schema honest against
the SDK's actual request/response shape.
"""

from collections.abc import Iterator, Sequence
from typing import NamedTuple

import anthropic
from anthropic import transform_schema
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request
from pydantic import ValidationError

from app.config import get_settings
from app.models import NoteExtraction

#: Caps THINKING PLUS RESPONSE TEXT, not just the answer. The answer itself is
#: a few hundred tokens; the headroom is for reasoning over a 20k-token
#: transcript. Also kept under the SDK's non-streaming timeout guard — this is
#: a background batch job, so latency does not matter but a hung request does.
MAX_TOKENS = 16_000

#: THINKING IS LEFT ON, and effort is what we turn down instead.
#:
#: Deliberately NOT `thinking={"type": "disabled"}`. Opus 5 accepts that below
#: `xhigh` effort so it will not error, but disabling thinking on this model
#: has two documented failure modes — tool calls emitted as plain text, and
#: `<thinking>` tags leaking into the visible response. Lower effort is the
#: same saving without either. The value itself comes from settings; see
#: `extraction_effort` in config.py and `phase_b_model_cost.md` §3.


class AnthropicNotConfigured(RuntimeError):
    """Raised when a live call is attempted without an `sk-ant-` key."""


class ExtractionUnavailable(RuntimeError):
    """The call was made and billed, but produced no usable structured output.

    NOT the same as "this conversation stated nothing" — that is a successful
    response whose `fields` list is empty, and it is a correct answer. This is
    the response we cannot read, and conflating the two is exactly the failure
    the module docstring warns about, so it is an exception rather than an
    empty result. Commit 3's bulk pass catches it per note, counts it, and
    keeps going.

    Two causes, both rare, both worth seeing in a summary:

      * `max_tokens` — the response was cut off. Truncated JSON is
        valid-so-far, not valid, so the schema guarantee does not hold and the
        SDK raises while validating.
      * `refusal`    — safety classifiers declined. The response is a normal
        HTTP 200 with no content to parse.
    """


def is_configured() -> bool:
    """True when `settings.anthropic_api_key` looks like a real console key."""
    return get_settings().anthropic_configured


def build_client(http_client=None) -> anthropic.Anthropic:
    """The configured SDK client.

    `http_client` exists for tests, which pass an `httpx2.MockTransport`. When
    one is supplied the key is not required — there is nothing to authenticate
    against.
    """
    settings = get_settings()
    if http_client is None and not settings.anthropic_configured:
        raise AnthropicNotConfigured(
            "ANTHROPIC_API_KEY not configured — add an sk-ant- key to backend/.env"
        )
    kwargs = {"api_key": settings.anthropic_api_key or "sk-ant-unused"}
    if http_client is not None:
        kwargs["http_client"] = http_client
    return anthropic.Anthropic(**kwargs)


def parse_note_extraction(*, system: str, user: str, http_client=None) -> tuple:
    """One constrained call. Returns (extraction, model, input_tokens, output_tokens).

    Raises `ExtractionUnavailable` when the response cannot be read — see that
    class for why a raise rather than an empty result.
    """
    settings = get_settings()
    client = build_client(http_client)
    # An empty `extraction_effort` omits `output_config` entirely rather than
    # sending an empty one — `claude-haiku-4-5` rejects the parameter outright.
    effort = settings.extraction_effort
    extra = {"output_config": {"effort": effort}} if effort else {}
    try:
        response = client.messages.parse(
            model=settings.anthropic_model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=NoteExtraction,
            **extra,
        )
    except ValidationError as exc:
        # The SDK validates the response against our schema and raises here.
        # In practice this is a `max_tokens` cut-off: the decoder cannot emit
        # invalid JSON, so the only way to get unparseable output is to stop
        # part way through valid output.
        raise ExtractionUnavailable(
            "the response did not parse against the extraction schema — "
            f"almost always a max_tokens cut-off (cap is {MAX_TOKENS})"
        ) from exc

    if response.parsed_output is None:
        raise ExtractionUnavailable(
            f"no structured output in the response (stop_reason={response.stop_reason!r})"
        )

    usage = response.usage
    return (
        response.parsed_output,
        response.model,
        getattr(usage, "input_tokens", None),
        getattr(usage, "output_tokens", None),
    )


# ── Streaming ────────────────────────────────────────────────────────────────
#
# A THIRD SURFACE, and the one Phase C exists to teach. The synchronous call
# computes the whole answer and then returns it; a brief over ~58K tokens of
# input takes tens of seconds to do that, and the user watches a spinner for all
# of it. Streaming returns the same answer as it is generated.
#
# Two properties drive every design decision downstream of here:
#
#   1. THE STATUS CODE IS COMMITTED BEFORE THE ANSWER IS. Once the first byte
#      is flushed the response is a 200, so a failure thirty seconds in cannot
#      become a 500 — the client has already been told everything is fine. The
#      router therefore frames the stream as typed events and a stream that ends
#      without a `done` is a failure BY CONSTRUCTION. Raw text streaming is the
#      rejected alternative: fewer lines, and it makes truncation silent.
#   2. `max_tokens` CAPS THINKING PLUS VISIBLE TEXT. Extraction's answers were a
#      few hundred tokens so this never bit; a brief is a page of prose over 58K
#      tokens of input with adaptive thinking on by default, and a cap sized for
#      the visible answer truncates mid-sentence while the user is reading it.
#
# Streaming is also not optional at this size: the SDK refuses a non-streaming
# request it estimates will exceed the HTTP timeout.

#: Caps thinking PLUS response text — see (2) above. A brief runs long because
#: it is reasoning over a whole opportunity, not because the prose is long.
BRIEF_MAX_TOKENS = 16_000


class StreamedText(NamedTuple):
    """What a completed stream reports once the text has all been yielded."""

    model: str
    input_tokens: int | None
    output_tokens: int | None
    cache_read_input_tokens: int | None
    cache_creation_input_tokens: int | None


def stream_text(
    *,
    instructions: str,
    stable: str,
    volatile: str,
    history: Sequence[dict] = (),
    http_client=None,
) -> Iterator[str | StreamedText]:
    """Stream one answer. Yields text chunks, then exactly one `StreamedText`.

    THE THREE-PART PROMPT IS A CACHING DECISION, not a formatting one. Caching
    is a prefix match, so `instructions` and `stable` — byte-identical on every
    call this app makes — become two system blocks with `cache_control` on the
    second, and `volatile` becomes the user turn behind the breakpoint. Reads
    cost 0.1x against a 1.25x write, so this pays for itself on the second call.
    `history` is appended AFTER the breakpoint, which is what keeps a multi-turn
    conversation reading the cache instead of rebuilding it every turn.

    The trailing `StreamedText` is how the caller learns what it just spent. It
    is yielded rather than returned so a generator-consuming route gets it
    without a second call — and it is the reason cost per brief is a measured
    number in this app from the first run rather than something reconstructed
    afterwards from a console log.
    """
    settings = get_settings()
    client = build_client(http_client)
    extra = {}
    if settings.brief_effort:
        extra["output_config"] = {"effort": settings.brief_effort}

    with client.messages.stream(
        model=settings.anthropic_model,
        max_tokens=BRIEF_MAX_TOKENS,
        system=[
            {"type": "text", "text": instructions},
            # The breakpoint. Everything above it is reused across calls.
            {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
        ],
        messages=[*history, {"role": "user", "content": volatile}],
        **extra,
    ) as stream:
        yield from stream.text_stream
        final = stream.get_final_message()

    usage = final.usage
    yield StreamedText(
        model=final.model,
        input_tokens=getattr(usage, "input_tokens", None),
        output_tokens=getattr(usage, "output_tokens", None),
        cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", None),
        cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", None),
    )


# ── One turn of the tool loop ────────────────────────────────────────────────
#
# A FOURTH SURFACE, and the first where the model decides what happens next.
# This function is deliberately ONE turn, not the loop: the loop — iteration
# cap, allowlist, terminal states, traces — is the lesson, so it lives in
# `services/agent.py` where it can be read and tested without a client.
#
# Three choices worth stating:
#
#   1. THE FINAL MESSAGE IS YIELDED WHOLE, not just its text. The loop needs
#      `stop_reason` to branch on, `usage` to trace, and `content` to append to
#      the history UNCHANGED — tool_use blocks the results answer, and the
#      thinking blocks the model reasons from between tool calls.
#   2. TOP-LEVEL `cache_control`. Every iteration resends tools + system + the
#      whole history; automatic caching moves the breakpoint to the end of each
#      request, so iteration n reads iterations 1..n-1 from cache at 0.1x.
#   3. NO `eager_input_streaming` on the tools. It streams large tool inputs
#      early at the price of the API no longer validating them. These inputs
#      are a query string and a few ids — nothing to stream early, and the
#      validation is worth keeping.

#: Per turn, caps thinking PLUS text PLUS tool-call input — the same reason the
#: brief's cap is generous. A turn cut off here ends the run as `max_tokens`.
AGENT_MAX_TOKENS = 16_000


def stream_turn(
    *,
    system: str,
    tools: Sequence[dict],
    messages: Sequence,
    tool_choice: dict | None = None,
    http_client=None,
) -> Iterator[str | anthropic.types.Message]:
    """Stream one model turn. Yields text chunks, then exactly one `Message`."""
    settings = get_settings()
    client = build_client(http_client)
    extra = {}
    if tool_choice:
        extra["tool_choice"] = tool_choice
    if settings.agent_effort:
        extra["output_config"] = {"effort": settings.agent_effort}

    with client.messages.stream(
        model=settings.anthropic_model,
        max_tokens=AGENT_MAX_TOKENS,
        system=system,
        tools=list(tools),
        messages=list(messages),
        cache_control={"type": "ephemeral"},
        **extra,
    ) as stream:
        yield from stream.text_stream
        yield stream.get_final_message()


# ── The Batch API ────────────────────────────────────────────────────────────
#
# A DIFFERENT SDK SURFACE, not a flag on the one above. The synchronous call is
# request/response over one open connection: the connection IS the handle on the
# work, so dropping it loses the work. A batch splits that into two resources —
# you POST N requests and get an id back immediately, then poll that id and
# stream the results later.
#
# Three consequences, and they are the whole reason this exists:
#
#   1. THE BATCH ID IS A DURABLE HANDLE. The process can die, the laptop can
#      sleep, you can Ctrl-C — the work keeps running server-side and the
#      results are retrievable for 29 days. `app.extract_all --batch-id` is
#      built on exactly this, so a crash after submission costs nothing.
#   2. RESULTS ARE UNORDERED AND INDIVIDUALLY STATUSED. Key by `custom_id`,
#      never by position, and read the per-line type: 80 requests can succeed
#      while 7 error inside one batch that reports `ended`.
#   3. HALF PRICE, IN EXCHANGE FOR LATENCY INDIFFERENCE. Anthropic runs the
#      requests when capacity is cheap; most batches land inside an hour and
#      the guarantee is 24 hours, after which anything unfinished comes back
#      `expired` — unbilled, and ours to resubmit. 90-odd notes with nobody
#      waiting is the definition of that trade.
#
# Wrong tool for: the Commit 2 button (a human is waiting), anything whose next
# request depends on this result (a batch has no loop), and small n (the
# polling and second parse path cost more than they save).

#: How long to wait between `processing_status` polls. Batches usually land far
#: inside their 24h window, and the endpoint is not something to hammer.
BATCH_POLL_SECONDS = 20


class BatchNotReady(RuntimeError):
    """Results were requested for a batch that has not ended."""


def extraction_output_config() -> dict:
    """`output_config` for one extraction request — effort AND the JSON schema.

    ONE SCHEMA, TWO SURFACES. The synchronous path lets the SDK derive the
    schema from `output_format=NoteExtraction`; the Batch API has no `.parse`
    helper, so the schema has to be built explicitly here. `transform_schema` is
    the SAME function the SDK calls internally to do it (it is exported from the
    package root for exactly this), so both paths send a schema derived from
    `NoteExtraction` itself. There is no hand-written second copy to drift out
    of step with the model, which is the failure this would otherwise invite:
    a bulk run measuring a prompt the button never sends.
    """
    settings = get_settings()
    config: dict = {"format": {"type": "json_schema", "schema": transform_schema(NoteExtraction)}}
    # Same reasoning as the synchronous path: an empty effort omits the key
    # rather than sending an empty one, because claude-haiku-4-5 rejects the
    # parameter outright and it is one of the models we benchmark.
    if settings.extraction_effort:
        config["effort"] = settings.extraction_effort
    return config


class BatchItem(NamedTuple):
    """One request to put in a batch. `custom_id` is how the answer finds its way home."""

    custom_id: str
    system: str
    user: str


def submit_extraction_batch(items: Sequence[BatchItem], *, http_client=None) -> str:
    """Submit N extraction requests as ONE batch. Returns the batch id.

    Returns as soon as the requests are accepted — nothing has been generated
    yet. THE RETURNED ID IS THE ONLY WAY BACK to work that is now being paid
    for, so a caller that does not persist or print it has bought something it
    cannot collect.
    """
    settings = get_settings()
    client = build_client(http_client)
    batch = client.messages.batches.create(
        requests=[
            Request(
                custom_id=item.custom_id,
                params=MessageCreateParamsNonStreaming(
                    model=settings.anthropic_model,
                    max_tokens=MAX_TOKENS,
                    system=item.system,
                    messages=[{"role": "user", "content": item.user}],
                    output_config=extraction_output_config(),
                ),
            )
            for item in items
        ]
    )
    return batch.id


class BatchProgress(NamedTuple):
    """A snapshot of one batch. `ended` means every request reached a terminal state."""

    ended: bool
    processing: int
    succeeded: int
    errored: int
    canceled: int
    expired: int

    @property
    def finished(self) -> int:
        return self.succeeded + self.errored + self.canceled + self.expired


def batch_progress(batch_id: str, *, http_client=None) -> BatchProgress:
    """Poll one batch. Cheap, unbilled, and safe to call from anywhere."""
    client = build_client(http_client)
    batch = client.messages.batches.retrieve(batch_id)
    counts = batch.request_counts
    return BatchProgress(
        ended=batch.processing_status == "ended",
        processing=counts.processing,
        succeeded=counts.succeeded,
        errored=counts.errored,
        canceled=counts.canceled,
        expired=counts.expired,
    )


class BatchExtraction(NamedTuple):
    """One line of a batch result file, decoded.

    `error` is None on success and a short human-readable reason otherwise.
    Every non-success is REPORTED RATHER THAN RAISED: one bad request must not
    cost the other ninety their results, and the note simply stays unstamped so
    the next run picks it up.
    """

    custom_id: str
    parsed: NoteExtraction | None
    model: str
    input_tokens: int | None
    output_tokens: int | None
    error: str | None


def iter_extraction_results(batch_id: str, *, http_client=None) -> Iterator[BatchExtraction]:
    """Stream a finished batch's results, decoded into `NoteExtraction` objects.

    Does the two jobs `messages.parse` does on the synchronous path — validate
    the response text against our Pydantic model, and surface a response that
    cannot be read as such rather than as an empty answer. The distinction is
    the same one `ExtractionUnavailable` exists for: "this conversation stated
    nothing" is a correct result, "we could not read the reply" is not, and
    conflating them is what costs a human their trust in the feature.
    """
    client = build_client(http_client)
    for entry in client.messages.batches.results(batch_id):
        result = entry.result
        if result.type != "succeeded":
            # errored / canceled / expired. `expired` is the 24h window closing
            # on unfinished work — unbilled, and simply resubmitted next run.
            detail = getattr(getattr(result, "error", None), "type", None)
            yield BatchExtraction(
                custom_id=entry.custom_id,
                parsed=None,
                model="",
                input_tokens=None,
                output_tokens=None,
                error=f"{result.type}{f' ({detail})' if detail else ''}",
            )
            continue

        message = result.message
        usage = message.usage
        input_tokens = getattr(usage, "input_tokens", None)
        output_tokens = getattr(usage, "output_tokens", None)
        text = next((b.text for b in message.content if b.type == "text"), None)

        if text is None:
            # A billed call with nothing to parse — a refusal is the realistic
            # cause, and it arrives as a normal success with no text block.
            yield BatchExtraction(
                custom_id=entry.custom_id,
                parsed=None,
                model=message.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                error=f"no structured output (stop_reason={message.stop_reason!r})",
            )
            continue

        try:
            parsed = NoteExtraction.model_validate_json(text)
        except ValidationError:
            # Structured output cannot emit invalid JSON, so the only way to get
            # unparseable text is to stop part way through valid text.
            yield BatchExtraction(
                custom_id=entry.custom_id,
                parsed=None,
                model=message.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                error=(
                    "did not parse against the extraction schema — almost always "
                    f"a max_tokens cut-off (cap is {MAX_TOKENS})"
                ),
            )
            continue

        yield BatchExtraction(
            custom_id=entry.custom_id,
            parsed=parsed,
            model=message.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error=None,
        )

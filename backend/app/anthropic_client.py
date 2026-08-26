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

import anthropic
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

"""Tests for Phase B Commit 1 — `app.anthropic_client`, `app.services.extract`.

FIXTURE-DRIVEN, NO NETWORK, NO DATABASE. Every test that exercises the SDK
injects an `httpx2.MockTransport`, so the real `anthropic` client really parses
a canned wire response — which keeps our Pydantic schema honest against the
SDK's actual request and response shape. Stubbing `anthropic_client` out
instead would test our mock, not our contract.

`services/extract` owns no SQL, so nothing here touches Postgres.
"""

import json
import random
from pathlib import Path

import httpx2
import pytest

from app import anthropic_client
from app.config import Settings
from app.enums import DropReason, ExtractableField
from app.models import ExtractedField, NoteExtraction
from app.services import extract

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "extraction_note.json").read_text())
NOTE = FIXTURE["note"]
SOURCE = extract.build_source_text(NOTE)


def _extraction(payload: dict) -> NoteExtraction:
    return NoteExtraction.model_validate(payload)


# ── the evidence check ───────────────────────────────────────────────────────


def test_well_evidenced_fields_all_survive() -> None:
    kept, dropped = extract.verify(_extraction(FIXTURE["response_ok"]), SOURCE)

    assert dropped == []
    assert {f.field for f in kept} == set(ExtractableField)


def test_evidence_spanning_a_line_break_still_matches() -> None:
    """A faithful copy differs from a wrapped transcript by whitespace alone.

    Without normalisation the check would reject good proposals for a reason
    that has nothing to do with whether the model made the value up.
    """
    quoted = "the Staff Backend Engineer\nopening we have"
    assert quoted in NOTE["transcript"]  # the source really is wrapped here
    assert " ".join(quoted.split()) not in NOTE["transcript"]  # unwrapped is NOT

    kept, dropped = extract.verify(
        NoteExtraction(
            fields=[
                ExtractedField(
                    field=ExtractableField.JOB_TITLE,
                    value="Staff Backend Engineer",
                    # copied with the wrap collapsed, as a model naturally would
                    evidence="the Staff Backend Engineer opening we have",
                )
            ]
        ),
        SOURCE,
    )
    assert dropped == []
    assert kept[0].value == "Staff Backend Engineer"


def test_a_value_invented_from_priors_is_dropped() -> None:
    """THE CHECK THAT MATTERS. To fabricate a value the model must also
    fabricate a quote, and a fabricated quote is not in the source."""
    kept, dropped = extract.verify(_extraction(FIXTURE["response_hallucinated"]), SOURCE)

    assert [f.field for f in kept] == [ExtractableField.JOB_TITLE]
    assert [(d.field, d.reason) for d in dropped] == [
        (ExtractableField.SALARY, DropReason.NO_EVIDENCE)
    ]


def test_empty_invalid_enum_and_duplicate_are_each_counted() -> None:
    kept, dropped = extract.verify(_extraction(FIXTURE["response_messy"]), SOURCE)

    assert [(d.field, d.reason) for d in dropped] == [
        # "Fully Remote" is not one of remote/hybrid/onsite
        (ExtractableField.WORK_MODE, DropReason.INVALID_ENUM),
        (ExtractableField.JOB_TITLE, DropReason.EMPTY_VALUE),
        # first `source` wins; the second is a counted drop
        (ExtractableField.SOURCE, DropReason.DUPLICATE_FIELD),
    ]
    assert [(f.field, f.value) for f in kept] == [(ExtractableField.SOURCE, "recruiter")]


def test_valid_enum_values_are_normalised_to_lowercase() -> None:
    kept, dropped = extract.verify(
        NoteExtraction(
            fields=[
                ExtractedField(
                    field=ExtractableField.WORK_MODE,
                    value="Remote",
                    evidence="so this one's fully remote, US only",
                )
            ]
        ),
        SOURCE,
    )
    assert dropped == []
    assert kept[0].value == "remote"


def test_free_text_values_are_not_normalised() -> None:
    """`salary` is free text on purpose — a range is a legitimate value."""
    kept, _ = extract.verify(_extraction(FIXTURE["response_ok"]), SOURCE)
    salary = next(f for f in kept if f.field == ExtractableField.SALARY)
    assert salary.value == "190-220k base"


# ── the typed notes (`body`) ─────────────────────────────────────────────────


def test_typed_notes_sit_between_summary_and_transcript_each_labelled() -> None:
    """Three kinds of evidence — a rewrite, typed text, speech — and a reader
    that cannot tell them apart cannot weigh them. Same order and labels as
    `brief._render_notes`."""
    summary = SOURCE.index("Summary:\n")
    typed = SOURCE.index("Typed notes (written or pasted by the candidate):\n")
    transcript = SOURCE.index("Transcript:\n")
    assert summary < typed < transcript
    assert NOTE["body"] in SOURCE


def test_a_url_only_in_the_typed_notes_produces_a_jd_url() -> None:
    """THE HOLE THIS SECTION CLOSES (`013_processing_pipeline.md` §2). Pasted links
    live in `body`; a source text without it rejects a correct quote as
    NO_EVIDENCE, and the URL never reaches `opportunities`."""
    url = "https://boards.example/acme/jobs/4417"
    assert url not in NOTE["ai_summary"] and url not in NOTE["transcript"]

    kept, dropped = extract.verify(
        NoteExtraction(
            fields=[ExtractedField(field=ExtractableField.JD_URL, value=url, evidence=url)]
        ),
        SOURCE,
    )
    assert dropped == []
    assert [(f.field, f.value) for f in kept] == [(ExtractableField.JD_URL, url)]


def test_a_value_that_is_its_own_evidence_is_not_rejected_for_length() -> None:
    """`jd_text` is quoted whole, so its value and its evidence are one string,
    and a real JD is kilobytes. The check is containment after whitespace
    folding — nothing in it is about length — so a long quote passes on the
    same rule as a short one. Pinned so that a future length cap has to be a
    decision rather than an accident."""
    rng = random.Random(4417)
    words = "own the routing service plans pick paths warehouses mentor engineers".split()
    lines = [" ".join(rng.choice(words) for _ in range(12)) for _ in range(120)]
    jd = "\n".join(lines)
    assert len(jd) > 8_000

    note = NOTE | {"body": f"Pasted JD:\n\n{jd}\n\nmy notes: ask about on-call"}
    kept, dropped = extract.verify(
        NoteExtraction(
            fields=[
                ExtractedField(
                    field=ExtractableField.JD_TEXT,
                    value=jd,
                    # copied with the wraps collapsed, as a model naturally would
                    evidence=" ".join(jd.split()),
                )
            ]
        ),
        extract.build_source_text(note),
    )
    assert dropped == []
    assert kept[0].value == jd


# ── the schema handed to the model ───────────────────────────────────────────


def test_extraction_schema_exposes_only_model_knowable_fields() -> None:
    """A guard on the two-model split.

    Anything added to `NoteExtraction` becomes a field the model is ASKED TO
    FILL IN. Bookkeeping — `model`, `prompt_version`, token counts — belongs on
    `ExtractionResult`, which is never handed to the model.
    """
    schema = NoteExtraction.model_json_schema()
    assert set(schema["properties"]) == {"fields"}
    assert set(schema["$defs"]["ExtractedField"]["properties"]) == {"field", "value", "evidence"}
    # the closed set is enforced BY THE DECODER, not by our code
    assert set(schema["$defs"]["ExtractableField"]["enum"]) == {f.value for f in ExtractableField}


# ── the client seam ──────────────────────────────────────────────────────────


def _mock_transport(payload: dict, *, seen: list | None = None) -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 4321, "output_tokens": 210},
                "content": [{"type": "text", "text": json.dumps(payload)}],
            },
        )

    return httpx2.MockTransport(handler)


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """No key: proves nothing here can reach the network even by accident."""
    fake = Settings(anthropic_api_key="", anthropic_model="claude-opus-5")
    monkeypatch.setattr(anthropic_client, "get_settings", lambda: fake)
    monkeypatch.setattr(extract, "get_settings", lambda: fake)


def test_live_call_without_a_key_raises_rather_than_returning_nothing() -> None:
    """A silent no-op extraction looks exactly like "this note said nothing" —
    the one wrong answer that costs a human their trust in the feature."""
    with pytest.raises(anthropic_client.AnthropicNotConfigured):
        anthropic_client.build_client()


def test_extract_from_note_returns_verified_proposals_and_stamps_provenance() -> None:
    sent: list[dict] = []
    result = extract.extract_from_note(
        NOTE,
        http_client=httpx2.Client(transport=_mock_transport(FIXTURE["response_ok"], seen=sent)),
    )

    assert result.note_id == 1
    assert {f.field for f in result.fields} == set(ExtractableField)
    assert result.dropped == []
    assert result.model == "claude-opus-5"
    assert result.prompt_version == Settings().extraction_prompt_version
    assert (result.input_tokens, result.output_tokens) == (4321, 210)

    # the request really carried a JSON-Schema constraint, not just a prompt
    (body,) = sent
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["effort"] == "medium"
    assert NOTE["transcript"] in body["messages"][0]["content"]


def test_effort_is_sent_explicitly_because_the_default_is_not_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On claude-opus-5 an omitted `thinking` runs adaptive at `high` effort,
    and thinking bills as output — so leaving it to the default is an unbounded
    output bill. See `requirements/006_phase_b_model_cost.md` §3."""
    fake = Settings(anthropic_api_key="", anthropic_model="claude-opus-5", extraction_effort="low")
    monkeypatch.setattr(anthropic_client, "get_settings", lambda: fake)
    monkeypatch.setattr(extract, "get_settings", lambda: fake)

    sent: list[dict] = []
    extract.extract_from_note(
        NOTE,
        http_client=httpx2.Client(transport=_mock_transport(FIXTURE["response_ok"], seen=sent)),
    )
    assert sent[0]["output_config"]["effort"] == "low"


def test_an_empty_effort_omits_the_parameter_for_models_that_reject_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`claude-haiku-4-5` rejects `output_config.effort` outright, and it is one
    of the models `006_phase_b_model_cost.md` §6 says to benchmark. Sending an empty
    `output_config` instead of omitting it would 400 that whole arm."""
    fake = Settings(anthropic_api_key="", anthropic_model="claude-haiku-4-5", extraction_effort="")
    monkeypatch.setattr(anthropic_client, "get_settings", lambda: fake)
    monkeypatch.setattr(extract, "get_settings", lambda: fake)

    sent: list[dict] = []
    extract.extract_from_note(
        NOTE,
        http_client=httpx2.Client(transport=_mock_transport(FIXTURE["response_ok"], seen=sent)),
    )
    # the schema constraint survives; only the effort dial is gone
    assert "effort" not in sent[0]["output_config"]
    assert sent[0]["output_config"]["format"]["type"] == "json_schema"


def test_extract_from_note_drops_the_invented_value_end_to_end() -> None:
    result = extract.extract_from_note(
        NOTE,
        http_client=httpx2.Client(transport=_mock_transport(FIXTURE["response_hallucinated"])),
    )
    assert [f.field for f in result.fields] == [ExtractableField.JOB_TITLE]
    assert [d.reason for d in result.dropped] == [DropReason.NO_EVIDENCE]


def test_a_note_with_no_text_never_makes_a_call() -> None:
    """Skip the round trip rather than paying for one that can only be empty."""

    def explode(request: httpx2.Request) -> httpx2.Response:  # pragma: no cover
        raise AssertionError("extract_from_note called the API for an empty note")

    result = extract.extract_from_note(
        {"id": 7, "title": "", "ai_summary": None, "transcript": None},
        http_client=httpx2.Client(transport=httpx2.MockTransport(explode)),
    )
    assert result.fields == []
    assert result.input_tokens is None
    assert result.prompt_version == Settings().extraction_prompt_version


def _responder(payload: dict) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=payload)

    return httpx2.Client(transport=httpx2.MockTransport(handler))


_BASE = {
    "id": "msg_x",
    "type": "message",
    "role": "assistant",
    "model": "claude-opus-5",
    "stop_sequence": None,
    "usage": {"input_tokens": 4321, "output_tokens": 12},
}


def test_a_conversation_that_states_nothing_is_a_successful_empty_result() -> None:
    """The correct answer for a note with no facts in it — NOT an error."""
    result = extract.extract_from_note(
        NOTE,
        http_client=_responder(
            {
                **_BASE,
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": '{"fields": []}'}],
            }
        ),
    )
    assert result.fields == []
    assert result.dropped == []
    assert result.input_tokens == 4321


def test_a_truncated_response_raises_rather_than_looking_like_an_empty_note() -> None:
    """At `max_tokens` the schema guarantee does not hold — truncated JSON is
    valid-so-far, not valid — and the SDK raises while validating it.

    Swallowing that into an empty result would make a billed, broken call
    indistinguishable from a conversation that stated nothing.
    """
    with pytest.raises(anthropic_client.ExtractionUnavailable, match="max_tokens"):
        extract.extract_from_note(
            NOTE,
            http_client=_responder(
                {
                    **_BASE,
                    "stop_reason": "max_tokens",
                    "content": [{"type": "text", "text": '{"fields": [{"field": "job_ti'}],
                }
            ),
        )


def test_a_refusal_raises_rather_than_looking_like_an_empty_note() -> None:
    """A refusal is a normal HTTP 200 with nothing to parse."""
    with pytest.raises(anthropic_client.ExtractionUnavailable, match="refusal"):
        extract.extract_from_note(
            NOTE,
            http_client=_responder(
                {
                    **_BASE,
                    "stop_reason": "refusal",
                    "content": [],
                    "stop_details": {"type": "refusal", "category": "cyber", "explanation": "x"},
                }
            ),
        )

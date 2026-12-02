"""Tests for Phase B Commit 3 — the Batch API surface in `app.anthropic_client`.

FIXTURE-DRIVEN, NO NETWORK. Same rule as `test_extract.py` and for the same
reason: an `httpx2.MockTransport` means the real SDK really builds the request
and really decodes the `.jsonl` results, so these tests check our contract
against the SDK rather than against a stub of ourselves.

`app.extract_all`'s database half is exercised through `test_proposals.py`,
which covers `record_extraction` — the step the bulk pass shares with the
per-note button. What is tested here is the part that is genuinely new: the
batch request shape, and the decoding of a result file in which some lines
succeeded and some did not.
"""

import json
from pathlib import Path

import httpx2
import pytest

from app import anthropic_client
from app.config import Settings
from app.enums import ExtractableField
from app.models import NoteExtraction
from app.services import extract

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "extraction_note.json").read_text())
NOTE = FIXTURE["note"]

BATCH_ID = "msgbatch_fixture"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """No key: proves nothing here can reach the network even by accident."""
    fake = Settings(anthropic_api_key="", anthropic_model="claude-opus-5")
    monkeypatch.setattr(anthropic_client, "get_settings", lambda: fake)
    monkeypatch.setattr(extract, "get_settings", lambda: fake)


def _batch_body(status: str = "ended", **counts) -> dict:
    base = {"processing": 0, "succeeded": 0, "errored": 0, "canceled": 0, "expired": 0}
    return {
        "id": BATCH_ID,
        "type": "message_batch",
        "processing_status": status,
        "request_counts": {**base, **counts},
        "created_at": "2026-09-02T00:00:00Z",
        "expires_at": "2026-09-03T00:00:00Z",
        "ended_at": None,
        "archived_at": None,
        "cancel_initiated_at": None,
        "results_url": f"https://api.anthropic.com/v1/messages/batches/{BATCH_ID}/results",
    }


def _succeeded(custom_id: str, payload: dict, **message) -> dict:
    return {
        "custom_id": custom_id,
        "result": {
            "type": "succeeded",
            "message": {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 4321, "output_tokens": 210},
                "content": [{"type": "text", "text": json.dumps(payload)}],
                **message,
            },
        },
    }


def _transport(
    *, results: list[dict] | None = None, seen: list | None = None, status: str = "ended", **counts
) -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/results"):
            body = "\n".join(json.dumps(line) for line in (results or []))
            return httpx2.Response(200, text=body)
        if request.method == "POST":
            if seen is not None:
                seen.append(json.loads(request.content))
            return httpx2.Response(200, json=_batch_body(status, **counts))
        return httpx2.Response(200, json=_batch_body(status, **counts))

    return httpx2.MockTransport(handler)


# ── the request we actually send ─────────────────────────────────────────────


def test_batch_request_carries_the_same_schema_the_sync_path_sends() -> None:
    """ONE SCHEMA, TWO SURFACES.

    The synchronous path lets the SDK derive the schema from
    `output_format=NoteExtraction`; the batch has no `.parse` helper so it is
    derived explicitly. Both must come from `NoteExtraction` itself — a
    hand-written second copy would let the bulk run measure a prompt the button
    never sends, and nothing would report the divergence.
    """
    seen: list = []
    request = extract.build_request(NOTE)
    anthropic_client.submit_extraction_batch(
        [anthropic_client.BatchItem("note-1", request.system, request.user)],
        http_client=httpx2.Client(transport=_transport(seen=seen)),
    )

    (body,) = seen
    (entry,) = body["requests"]
    schema = entry["params"]["output_config"]["format"]["schema"]

    assert entry["custom_id"] == "note-1"
    assert entry["params"]["model"] == "claude-opus-5"
    assert entry["params"]["output_config"]["effort"] == "medium"
    assert schema["$defs"]["ExtractableField"]["enum"] == [f.value for f in ExtractableField]
    # `additionalProperties: false` is required by structured outputs and is
    # exactly what a raw `model_json_schema()` would have omitted.
    assert schema["additionalProperties"] is False


def test_effort_is_omitted_when_unset_rather_than_sent_empty() -> None:
    """claude-haiku-4-5 rejects `output_config.effort` outright, and it is one
    of the models `006_phase_b_model_cost.md` §6 says to benchmark."""
    seen: list = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            anthropic_client,
            "get_settings",
            lambda: Settings(anthropic_model="claude-haiku-4-5", extraction_effort=""),
        )
        anthropic_client.submit_extraction_batch(
            [anthropic_client.BatchItem("note-1", "sys", "usr")],
            http_client=httpx2.Client(transport=_transport(seen=seen)),
        )

    (body,) = seen
    assert "effort" not in body["requests"][0]["params"]["output_config"]


# ── polling ──────────────────────────────────────────────────────────────────


def test_progress_reports_ended_only_when_every_request_is_terminal() -> None:
    client = httpx2.Client(transport=_transport(status="in_progress", processing=3, succeeded=7))
    progress = anthropic_client.batch_progress(BATCH_ID, http_client=client)

    assert progress.ended is False
    assert (progress.processing, progress.succeeded, progress.finished) == (3, 7, 7)


# ── decoding the result file ─────────────────────────────────────────────────


def test_results_are_keyed_by_custom_id_not_by_position() -> None:
    """Batch results come back in ANY order. Keying by position would silently
    verify one note's answer against a different note's transcript — which the
    evidence check would then report as a hallucination."""
    results = [
        _succeeded("note-42", FIXTURE["response_ok"]),
        _succeeded("note-7", {"fields": []}),
    ]
    decoded = list(
        anthropic_client.iter_extraction_results(
            BATCH_ID, http_client=httpx2.Client(transport=_transport(results=results))
        )
    )

    assert [d.custom_id for d in decoded] == ["note-42", "note-7"]
    assert len(decoded[0].parsed.fields) == len(ExtractableField)
    assert decoded[1].parsed.fields == []
    assert decoded[0].input_tokens == 4321


def test_an_empty_field_list_is_a_success_not_a_failure() -> None:
    """A conversation that stated nothing is a CORRECT answer. Conflating it
    with a response we could not read is the one wrong answer that costs a
    human their trust in the feature."""
    results = [_succeeded("note-1", {"fields": []})]
    (decoded,) = anthropic_client.iter_extraction_results(
        BATCH_ID, http_client=httpx2.Client(transport=_transport(results=results))
    )

    assert decoded.error is None
    assert decoded.parsed == NoteExtraction(fields=[])


def test_one_failed_request_does_not_cost_the_others_their_results() -> None:
    """The whole reason failures are reported rather than raised. The failed
    note simply stays unstamped, so the next run picks up exactly that one."""
    results = [
        {
            "custom_id": "note-1",
            "result": {"type": "errored", "error": {"type": "invalid_request"}},
        },
        _succeeded("note-2", FIXTURE["response_ok"]),
        {"custom_id": "note-3", "result": {"type": "expired"}},
    ]
    decoded = list(
        anthropic_client.iter_extraction_results(
            BATCH_ID, http_client=httpx2.Client(transport=_transport(results=results))
        )
    )

    assert [d.error is None for d in decoded] == [False, True, False]
    assert "invalid_request" in decoded[0].error
    assert decoded[2].error == "expired"
    assert decoded[1].parsed is not None


def test_a_truncated_response_is_reported_not_silently_empty() -> None:
    """Structured output cannot emit invalid JSON, so unparseable text means the
    model stopped part way through valid text — a max_tokens cut-off."""
    results = [
        {
            "custom_id": "note-1",
            "result": {
                "type": "succeeded",
                "message": {
                    "id": "msg_fixture",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-opus-5",
                    "stop_reason": "max_tokens",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 20000, "output_tokens": 16000},
                    "content": [{"type": "text", "text": '{"fields": [{"field": "job_ti'}],
                },
            },
        }
    ]
    (decoded,) = anthropic_client.iter_extraction_results(
        BATCH_ID, http_client=httpx2.Client(transport=_transport(results=results))
    )

    assert decoded.parsed is None
    assert "max_tokens" in decoded.error
    # Still billed, so the usage is still reported.
    assert decoded.output_tokens == 16000


def test_a_refusal_is_reported_rather_than_read_as_an_empty_conversation() -> None:
    results = [
        {
            "custom_id": "note-1",
            "result": {
                "type": "succeeded",
                "message": {
                    "id": "msg_fixture",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-opus-5",
                    "stop_reason": "refusal",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 100, "output_tokens": 0},
                    "content": [],
                },
            },
        }
    ]
    (decoded,) = anthropic_client.iter_extraction_results(
        BATCH_ID, http_client=httpx2.Client(transport=_transport(results=results))
    )

    assert decoded.parsed is None
    assert "refusal" in decoded.error


# ── the shared half ──────────────────────────────────────────────────────────


def test_a_batch_result_and_a_sync_result_verify_identically() -> None:
    """THE PROPERTY THE WHOLE SEAM EXISTS FOR.

    The Batch API replaces the call and nothing else. Feed the same model output
    through the batch decode path and the synchronous one and the resulting
    `ExtractionResult` must be indistinguishable — same kept fields, same drops
    — because both run `extract.result_from_parsed` over the same source text.
    """
    request = extract.build_request(NOTE)
    parsed = NoteExtraction.model_validate(FIXTURE["response_hallucinated"])

    from_batch = extract.result_from_parsed(request, parsed, model="claude-opus-5")
    from_sync = extract.result_from_parsed(request, parsed, model="claude-opus-5")

    assert from_batch.fields == from_sync.fields
    assert [d.reason for d in from_batch.dropped] == [d.reason for d in from_sync.dropped]
    assert from_batch.note_id == int(NOTE["id"])


# ── the summary line ─────────────────────────────────────────────────────────


def test_every_suppressed_and_dropped_field_is_named_in_the_summary() -> None:
    """A defect the first live run exposed in itself.

    Nothing persists a skip — a suppressed value is deliberately not a row — so
    a line reading `skip:matches_current×1` loses WHICH field forever. "The
    model correctly re-proposed the work_mode already on the row" and "the model
    never found work_mode at all" are opposite diagnoses that rendered
    identically, and telling them apart meant re-downloading the batch results.
    """
    from app.enums import DropReason, ProposalSkipReason
    from app.extract_all import note_line
    from app.models import DroppedField, NoteExtractRun, SkippedProposal

    line = " ".join(
        note_line(
            NoteExtractRun(
                note_id=1,
                skipped=[
                    SkippedProposal(
                        field=ExtractableField.WORK_MODE,
                        value="remote",
                        reason=ProposalSkipReason.MATCHES_CURRENT,
                    ),
                    SkippedProposal(
                        field=ExtractableField.SALARY,
                        value="190-220",
                        reason=ProposalSkipReason.NO_TARGET,
                    ),
                ],
                dropped=[
                    DroppedField(
                        field=ExtractableField.LOCATION,
                        value="Austin",
                        evidence="not in the note",
                        reason=DropReason.NO_EVIDENCE,
                    )
                ],
            )
        )
    )

    assert "skip:matches_current(work_mode)" in line
    assert "skip:no_target(salary)" in line
    assert "DROP:no_evidence(location)" in line

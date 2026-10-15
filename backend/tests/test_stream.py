"""Tests for the streaming seam and the SSE route.  Phase C, Commit 2.

NO NETWORK. The client is driven by an `httpx2.MockTransport` serving a canned
SSE wire response, so the real `anthropic` SDK really parses a real stream —
same rule and same reason as `test_extract.py`. Stubbing `anthropic_client` out
would test our mock rather than our contract.

The interesting assertions here are not "does text come back". They are the two
properties that only exist BECAUSE this is a stream:

  * a failure after the first byte cannot be a 5xx, so it has to be a frame;
  * a frame boundary has nothing to do with a network chunk boundary.
"""

import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import anthropic_client
from app.config import Settings
from app.routers import brief as brief_router


def _sse_wire(texts: list[str], *, usage: dict | None = None) -> bytes:
    """A canned Messages-API stream, in the wire format the SDK parses."""
    usage = usage or {
        "input_tokens": 57_000,
        "output_tokens": 120,
        "cache_read_input_tokens": 9_000,
    }
    events = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-opus-5",
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": usage["input_tokens"], "output_tokens": 0},
                },
            },
        ),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
    ]
    for text in texts:
        events.append(
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": text},
                },
            )
        )
    events.append(("content_block_stop", {"type": "content_block_stop", "index": 0}))
    events.append(
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": usage,
            },
        )
    )
    events.append(("message_stop", {"type": "message_stop"}))
    return "".join(f"event: {name}\ndata: {json.dumps(body)}\n\n" for name, body in events).encode()


def _client(texts: list[str], *, seen: list | None = None) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx2.Response(
            200, content=_sse_wire(texts), headers={"content-type": "text/event-stream"}
        )

    return httpx2.Client(transport=httpx2.MockTransport(handler))


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        anthropic_client,
        "get_settings",
        lambda: Settings(anthropic_model="claude-opus-5", brief_effort="medium"),
    )


# ── the client seam ──────────────────────────────────────────────────────────


def test_stream_text_yields_chunks_then_exactly_one_usage_record() -> None:
    out = list(
        anthropic_client.stream_text(
            instructions="I", stable="S", volatile="V", http_client=_client(["a", "b", "c"])
        )
    )
    assert [c for c in out if isinstance(c, str)] == ["a", "b", "c"]

    finals = [c for c in out if isinstance(c, anthropic_client.StreamedText)]
    assert len(finals) == 1
    assert finals[0] is out[-1], "usage must arrive last — it is not known until the end"
    assert finals[0].input_tokens == 57_000
    assert finals[0].cache_read_input_tokens == 9_000


def test_the_cache_breakpoint_is_on_the_stable_block_and_only_there() -> None:
    """The whole reason `render()` returns three parts.

    Caching is a prefix match, so `cache_control` belongs on the LAST block that
    never changes. On the volatile block it would write a new cache entry per
    call and read none; absent entirely it would cache nothing.
    """
    sent: list[dict] = []
    list(
        anthropic_client.stream_text(
            instructions="INSTRUCTIONS",
            stable="PROFILE",
            volatile="THIS OPPORTUNITY",
            http_client=_client(["x"], seen=sent),
        )
    )
    system = sent[0]["system"]
    assert [b["text"] for b in system] == ["INSTRUCTIONS", "PROFILE"]
    assert "cache_control" not in system[0]
    assert system[1]["cache_control"] == {"type": "ephemeral"}
    # …and the volatile half is the user turn, behind the breakpoint.
    assert sent[0]["messages"][-1]["content"] == "THIS OPPORTUNITY"


def test_history_lands_after_the_breakpoint() -> None:
    """What keeps a multi-turn conversation reading the cache instead of
    rebuilding the prefix every turn (Commit 3 depends on this)."""
    sent: list[dict] = []
    history = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
    list(
        anthropic_client.stream_text(
            instructions="I",
            stable="S",
            volatile="q2",
            history=history,
            http_client=_client(["x"], seen=sent),
        )
    )
    assert [m["content"] for m in sent[0]["messages"]] == ["q1", "a1", "q2"]


def test_max_tokens_leaves_room_for_thinking() -> None:
    """`max_tokens` caps thinking PLUS visible text on this model. A cap sized
    for the prose truncates mid-brief — and on a stream the user watches it."""
    sent: list[dict] = []
    list(
        anthropic_client.stream_text(
            instructions="I", stable="S", volatile="V", http_client=_client(["x"], seen=sent)
        )
    )
    assert sent[0]["max_tokens"] == anthropic_client.BRIEF_MAX_TOKENS >= 16_000


# ── the route's framing ──────────────────────────────────────────────────────


def _read_frames(body: str) -> list[tuple[str, dict]]:
    frames = []
    for raw in body.split("\n\n"):
        if not raw.strip():
            continue
        event = next(line[6:].strip() for line in raw.split("\n") if line.startswith("event:"))
        data = next(line[5:].strip() for line in raw.split("\n") if line.startswith("data:"))
        frames.append((event, json.loads(data)))
    return frames


def _route_client(monkeypatch: pytest.MonkeyPatch, events) -> TestClient:
    from app.main import app
    from app.models import AssembledContext, OpportunityOut

    monkeypatch.setattr(
        brief_router, "get_settings", lambda: Settings(anthropic_api_key="sk-ant-test")
    )
    ctx = AssembledContext(
        opportunity=OpportunityOut(
            id=1,
            status="interviewing",
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )
    )
    monkeypatch.setattr(brief_router.brief_service, "assemble", lambda _id: ctx)
    monkeypatch.setattr(brief_router.anthropic_client, "stream_text", events)
    _stub_history(monkeypatch)
    return TestClient(app)


#: What the route asked `brief_history` to record, newest last. The store
#: itself is tested against Postgres in `test_brief_history.py`; here only the
#: route's half of the contract — what it records, and when — is under test.
_RECORDED: list[dict] = []


def _stub_history(monkeypatch: pytest.MonkeyPatch) -> None:
    _RECORDED.clear()
    monkeypatch.setattr(brief_router.brief_history, "open_brief", lambda _ctx, _est: 7)

    def finish(brief_id, status, text, usage=None, error=None):
        _RECORDED.append(
            {"id": brief_id, "status": status, "text": text, "usage": usage, "error": error}
        )

    monkeypatch.setattr(brief_router.brief_history, "finish_brief", finish)


def test_route_emits_start_tokens_and_done(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(**_kwargs):
        yield "Round 3 with this company"
        yield anthropic_client.StreamedText("claude-opus-5", 57_000, 120, 9_000, 0)

    with _route_client(monkeypatch, fake) as client:
        body = client.post("/api/opportunities/1/brief").text

    frames = _read_frames(body)
    assert [name for name, _ in frames] == ["start", "token", "done"]
    assert frames[1][1]["text"] == "Round 3 with this company"
    assert frames[2][1]["input_tokens"] == 57_000
    assert frames[0][1]["brief_id"] == 7
    [record] = _RECORDED
    assert record["status"] == "completed"
    assert record["text"] == "Round 3 with this company"
    assert record["usage"]["input_tokens"] == 57_000


def test_a_failure_mid_stream_is_a_frame_and_not_a_500(monkeypatch: pytest.MonkeyPatch) -> None:
    """THE streaming-specific failure mode.

    The status line is committed as 200 the moment the first byte flushes, so an
    exception thirty seconds later cannot become a 500. Raising would drop the
    connection, which to the client is indistinguishable from a completed short
    answer — the exact conflation Phase B's `ExtractionUnavailable` exists to
    prevent, one layer up.
    """

    def fake(**_kwargs):
        yield "half an answer"
        raise RuntimeError("upstream went away")

    with _route_client(monkeypatch, fake) as client:
        response = client.post("/api/opportunities/1/brief")

    assert response.status_code == 200, "the status was already sent — it cannot report this"
    frames = _read_frames(response.text)
    assert [name for name, _ in frames] == ["start", "token", "error"]
    assert "upstream went away" in frames[-1][1]["message"]
    assert "done" not in [name for name, _ in frames], (
        "no done frame — which is how the client knows this failed"
    )
    [record] = _RECORDED
    assert record["status"] == "error"
    assert record["text"] == "half an answer", "partial text is kept — it was paid for"
    assert "upstream went away" in record["error"]


def test_a_stream_abandoned_mid_answer_is_closed_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A closed tab or the stop button. The generator is closed at a yield; the
    row must not stay `running`, and must never become the latest brief."""

    def fake(**_kwargs):
        yield "first"
        yield "second"
        yield anthropic_client.StreamedText("claude-opus-5", 1, 1, 0, 0)

    _route_client(monkeypatch, fake)  # installs the stubs
    events = brief_router._brief_events(1)
    next(events)  # start
    next(events)  # token "first"
    events.close()

    [record] = _RECORDED
    assert record["status"] == "error"
    assert record["error"] == "consumer went away"
    assert record["text"] == "first"


def test_unknown_opportunity_404s_before_the_stream_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one failure that can still be an honest status code, kept as one."""
    from app.main import app

    monkeypatch.setattr(
        brief_router, "get_settings", lambda: Settings(anthropic_api_key="sk-ant-test")
    )
    monkeypatch.setattr(brief_router.brief_service, "assemble", lambda _id: None)
    with TestClient(app) as client:
        assert client.post("/api/opportunities/999/brief").status_code == 404


def test_missing_api_key_503s_rather_than_streaming_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import app

    monkeypatch.setattr(brief_router, "get_settings", lambda: Settings(anthropic_api_key=""))
    with TestClient(app) as client:
        assert client.post("/api/opportunities/1/brief").status_code == 503

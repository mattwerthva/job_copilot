"""Tests for `app.services.agent` — the tool loop, Phase E Commit 1.

No network: every model turn is a canned stream served through an
`httpx2.MockTransport`, so the REAL SDK parses each turn and the loop is tested
against the wire format it will meet in production. Each test scripts the
turns a model would take and asserts what the loop did with them.

The properties that matter, one test or more each: the history the loop sends
back is valid (whole assistant content, one result per call, all results in
one message); every exit is its own recorded state; the turn that hits the cap,
runs out of tokens or is refused never has its tool calls run; the allowlist
holds; and no run is ever left `running`.
"""

import json
from collections.abc import Iterator

import httpx2
import psycopg
import pytest

from app import db
from app.enums import AgentRunStatus
from app.services import agent, agent_tools
from tests.conftest import TEST_DATABASE_URL


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, notes, emails, status_changes, "
            "agent_runs, agent_steps RESTART IDENTITY CASCADE"
        )
    yield


# ── a scripted model ──────────────────────────────────────────────────────────


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _call(name: str, tool_input: dict, tool_id: str) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def _turn(blocks: list[dict], stop_reason: str, *, input_tokens: int = 1000) -> bytes:
    """One streamed model turn, in the wire format the SDK parses: text arrives
    as text deltas, tool input as JSON deltas, the stop reason last."""
    events: list[tuple[str, dict]] = [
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
                    "usage": {"input_tokens": input_tokens, "output_tokens": 0},
                },
            },
        )
    ]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        else:
            start = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        events += [
            (
                "content_block_start",
                {"type": "content_block_start", "index": index, "content_block": start},
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": index, "delta": delta},
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": index}),
        ]
    events += [
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 50, "cache_read_input_tokens": 200},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {n}\ndata: {json.dumps(b)}\n\n" for n, b in events).encode()


def _model(turns: list[bytes], seen: list[dict]) -> httpx2.Client:
    """Serves `turns` in order and records every request body it was sent."""
    queue = list(turns)

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        if not queue:
            raise AssertionError("the loop asked for more turns than the test scripted")
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=queue.pop(0)
        )

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def _run(turns: list[bytes], **kwargs) -> tuple[list, list[dict]]:
    seen: list[dict] = []
    events = list(
        agent.run("What should I do this week?", http_client=_model(turns, seen), **kwargs)
    )
    return events, seen


def _run_row(run_id: int) -> dict:
    return db.query_one("SELECT * FROM agent_runs WHERE id = %s", (run_id,))


def _steps(run_id: int) -> list[dict]:
    return db.query("SELECT * FROM agent_steps WHERE run_id = %s ORDER BY seq", (run_id,))


# ── the happy path, and the history it sends back ─────────────────────────────


def test_a_tool_turn_then_an_answer_completes() -> None:
    events, seen = _run(
        [
            _turn([_text("Checking."), _call("get_profile", {}, "toolu_1")], "tool_use"),
            _turn([_text("Here is the plan.")], "end_turn"),
        ]
    )

    kinds = [type(e).__name__ for e in events]
    assert kinds == ["RunStarted", "Token", "ToolCall", "ToolResult", "Token", "Done"]
    done = events[-1]
    assert done.status is AgentRunStatus.COMPLETED and done.iterations == 2
    assert done.usage.input_tokens == 2000 and done.usage.cache_read_input_tokens == 400

    row = _run_row(done.run_id)
    assert row["status"] == "completed" and row["final_text"] == "Here is the plan."
    assert row["finished_at"] is not None and row["output_tokens"] == 100
    assert [(s["kind"], s["iteration"]) for s in _steps(done.run_id)] == [
        ("model", 1),
        ("tool", 1),
        ("model", 2),
    ]


def test_the_second_request_carries_the_whole_assistant_turn_and_its_result() -> None:
    _, seen = _run(
        [
            _turn([_text("Checking."), _call("get_profile", {}, "toolu_1")], "tool_use"),
            _turn([_text("Done.")], "end_turn"),
        ]
    )
    history = seen[1]["messages"]
    assert [m["role"] for m in history] == ["user", "assistant", "user"]
    assert [b["type"] for b in history[1]["content"]] == ["text", "tool_use"]
    (result,) = history[2]["content"]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1"
    assert json.loads(result["content"]) == {"documents": []}


def test_parallel_calls_come_back_in_one_message() -> None:
    _, seen = _run(
        [
            _turn(
                [_call("get_profile", {}, "toolu_a"), _call("list_opportunities", {}, "toolu_b")],
                "tool_use",
            ),
            _turn([_text("Done.")], "end_turn"),
        ]
    )
    results = seen[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b"]


def test_each_request_offers_only_the_allowlist() -> None:
    _, seen = _run([_turn([_text("ok")], "end_turn")], allowlist=["get_note", "get_profile"])
    assert [t["name"] for t in seen[0]["tools"]] == ["get_profile", "get_note"]


# ── every exit is its own state ───────────────────────────────────────────────


def test_the_last_call_has_tools_off_and_its_answer_is_kept_as_cap_hit() -> None:
    events, seen = _run(
        [
            _turn([_call("get_profile", {}, "toolu_1")], "tool_use"),
            _turn([_text("From your profile: follow up with Acme.")], "end_turn"),
        ],
        max_iterations=2,
    )
    done = events[-1]
    assert done.status is AgentRunStatus.CAP_HIT and done.iterations == 2
    assert "tool_choice" not in seen[0]
    assert seen[1]["tool_choice"] == {"type": "none"}
    assert seen[1]["tools"], "tools stay defined: the history holds tool_use blocks"
    # The nudge rides in the results message, after the tool_result.
    last_user = seen[1]["messages"][-1]["content"]
    assert [b["type"] for b in last_user] == ["tool_result", "text"]
    assert "no tool calls left" in last_user[1]["text"]
    row = _run_row(done.run_id)
    assert row["status"] == "cap_hit"
    assert row["final_text"] == "From your profile: follow up with Acme."


def test_a_tool_call_on_the_forced_turn_is_still_not_run() -> None:
    events, seen = _run(
        [
            _turn([_call("get_profile", {}, "toolu_1")], "tool_use"),
            _turn([_call("list_opportunities", {}, "toolu_2")], "tool_use"),
        ],
        max_iterations=2,
    )
    done = events[-1]
    assert done.status is AgentRunStatus.CAP_HIT and len(seen) == 2
    steps = _steps(done.run_id)
    assert [s["tool_name"] for s in steps if s["kind"] == "tool"] == ["get_profile"]


def test_a_one_call_run_answers_with_tools_off() -> None:
    events, seen = _run([_turn([_text("ok")], "end_turn")], max_iterations=1)
    assert events[-1].status is AgentRunStatus.CAP_HIT
    assert seen[0]["tool_choice"] == {"type": "none"}
    assert seen[0]["messages"][0]["content"] == "What should I do this week?"


@pytest.mark.parametrize(
    ("stop_reason", "status"),
    [("max_tokens", AgentRunStatus.MAX_TOKENS), ("refusal", AgentRunStatus.REFUSED)],
)
def test_a_cut_off_or_refused_turn_never_runs_its_tools(
    stop_reason: str, status: AgentRunStatus
) -> None:
    events, _ = _run([_turn([_call("list_opportunities", {}, "toolu_1")], stop_reason)])
    done = events[-1]
    assert done.status is status
    assert not any(isinstance(e, agent.ToolCall) for e in events)
    assert [s["kind"] for s in _steps(done.run_id)] == ["model"]


def test_tool_use_with_no_calls_is_an_error_not_an_empty_result_message() -> None:
    events, _ = _run([_turn([_text("hmm")], "tool_use")])
    assert events[-1].status is AgentRunStatus.ERROR
    assert "unexpected stop_reason" in events[-1].error


def test_an_api_error_fails_the_run_and_records_it() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            400,
            json={"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}},
        )

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    events = list(agent.run("hi", http_client=client))
    assert isinstance(events[-1], agent.Failed)
    row = _run_row(events[-1].run_id)
    assert row["status"] == "error" and "BadRequestError" in row["error"]


def test_a_consumer_that_goes_away_leaves_no_run_running() -> None:
    seen: list[dict] = []
    stream = agent.run(
        "hi",
        http_client=_model(
            [
                _turn([_call("get_profile", {}, "toolu_1")], "tool_use"),
                _turn([_text("never read")], "end_turn"),
            ],
            seen,
        ),
    )
    run_id = next(stream).run_id
    for event in stream:
        if isinstance(event, agent.ToolCall):
            break
    stream.close()

    row = _run_row(run_id)
    assert row["status"] == "error" and row["error"] == "consumer went away"


# ── tools fail as results, and the run carries on ─────────────────────────────


def test_a_refused_tool_is_fed_back_as_an_error_and_the_run_continues() -> None:
    events, seen = _run(
        [
            _turn([_call("search_notes", {"query": "kafka"}, "toolu_1")], "tool_use"),
            _turn([_text("I could not search.")], "end_turn"),
        ],
        allowlist=["get_profile"],
    )
    assert events[-1].status is AgentRunStatus.COMPLETED
    (result,) = seen[1]["messages"][2]["content"]
    assert result["is_error"] is True
    (tool_step,) = [s for s in _steps(events[-1].run_id) if s["kind"] == "tool"]
    assert tool_step["error"] == "not_allowed" and tool_step["tool_input"] == {"query": "kafka"}


def test_a_tool_that_raises_is_fed_back_and_traced(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("voyage is down")

    monkeypatch.setattr(agent_tools.retrieval, "retrieve", broken)
    events, seen = _run(
        [
            _turn([_call("search_notes", {"query": "kafka"}, "toolu_1")], "tool_use"),
            _turn([_text("Search is unavailable.")], "end_turn"),
        ]
    )
    (result,) = seen[1]["messages"][2]["content"]
    assert result["is_error"] is True and "voyage is down" in result["content"]
    (tool_step,) = [s for s in _steps(events[-1].run_id) if s["kind"] == "tool"]
    assert tool_step["error"] == "exception" and tool_step["result"] == result["content"]


def test_an_unknown_allowlist_entry_is_refused_before_anything_is_spent() -> None:
    seen: list[dict] = []
    with pytest.raises(ValueError):
        next(agent.run("hi", allowlist=["drop_tables"], http_client=_model([], seen)))
    assert seen == [] and db.query("SELECT id FROM agent_runs") == []


# ── the route: framing, not the loop again ───────────────────────────────────


def _frames(body: str) -> list[tuple[str, dict]]:
    frames = []
    for block in body.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        frames.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return frames


def _route(monkeypatch: pytest.MonkeyPatch, events: list, key: str = "sk-ant-test"):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import app
    from app.routers import agent as agent_router

    seen = {}

    def fake_run(prompt, allowlist):
        seen["allowlist"] = allowlist
        yield from events

    monkeypatch.setattr(agent_router.agent, "run", fake_run)
    monkeypatch.setattr(agent_router, "get_settings", lambda: Settings(anthropic_api_key=key))
    return TestClient(app), seen


def test_the_route_frames_every_event(monkeypatch: pytest.MonkeyPatch) -> None:
    events = [
        agent.RunStarted(7),
        agent.Token("Looking."),
        agent.ToolCall(1, "toolu_1", "get_profile", {}),
        agent.ToolResult(1, "toolu_1", "get_profile", False, None, 18, 3),
        agent.Done(7, AgentRunStatus.CAP_HIT, 8, agent.Usage(10, 2, 5, 1)),
    ]
    client, seen = _route(monkeypatch, events)
    response = client.post("/api/agent/runs", json={"prompt": "this week?"})
    assert response.status_code == 200
    frames = _frames(response.text)
    assert [name for name, _ in frames] == ["start", "token", "tool_call", "tool_result", "done"]
    # Interactive runs hold the write tools too (Commit 2): every write is gated.
    assert frames[0][1] == {"run_id": 7, "allowlist": list(agent_tools.ALL_TOOLS)}
    assert frames[2][1] == {"iteration": 1, "id": "toolu_1", "name": "get_profile", "input": {}}
    assert frames[3][1]["id"] == "toolu_1" and frames[3][1]["chars"] == 18
    assert frames[4][1]["status"] == "cap_hit" and frames[4][1]["usage"]["input_tokens"] == 10
    assert seen["allowlist"] == list(agent_tools.ALL_TOOLS)


def test_a_failed_run_is_an_error_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _route(monkeypatch, [agent.RunStarted(3), agent.Failed(3, "APIError: boom")])
    frames = _frames(client.post("/api/agent/runs", json={"prompt": "x"}).text)
    assert frames[-1] == ("error", {"run_id": 3, "message": "APIError: boom"})


def test_an_unknown_tool_in_the_allowlist_is_a_422(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _route(monkeypatch, [])
    response = client.post("/api/agent/runs", json={"prompt": "x", "allowlist": ["drop_tables"]})
    assert response.status_code == 422


def test_no_api_key_is_a_503_not_a_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _route(monkeypatch, [], key="")
    assert client.post("/api/agent/runs", json={"prompt": "x"}).status_code == 503


def test_a_failure_before_the_run_exists_is_still_an_error_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import app
    from app.routers import agent as agent_router

    def no_table(prompt, allowlist):
        raise RuntimeError('relation "agent_runs" does not exist')
        yield  # pragma: no cover — makes this a generator, like the real one

    monkeypatch.setattr(agent_router.agent, "run", no_table)
    monkeypatch.setattr(
        agent_router, "get_settings", lambda: Settings(anthropic_api_key="sk-ant-x")
    )
    frames = _frames(TestClient(app).post("/api/agent/runs", json={"prompt": "x"}).text)
    assert frames == [
        ("error", {"run_id": None, "message": 'RuntimeError: relation "agent_runs" does not exist'})
    ]


# ── run history (1c): what was written can be read back ──────────────────────


def test_a_finished_run_reads_back_with_every_step_in_order() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    events, _ = _run(
        [
            _turn([_text("Checking."), _call("get_profile", {}, "toolu_1")], "tool_use"),
            _turn([_text("Here is the plan.")], "end_turn"),
        ]
    )
    run_id = events[-1].run_id
    client = TestClient(app)

    listed = client.get("/api/agent/runs").json()
    assert [r["id"] for r in listed] == [run_id]
    assert listed[0]["status"] == "completed" and "steps" not in listed[0]

    detail = client.get(f"/api/agent/runs/{run_id}").json()
    assert detail["final_text"] == "Here is the plan."
    assert [(s["seq"], s["kind"]) for s in detail["steps"]] == [
        (1, "model"),
        (2, "tool"),
        (3, "model"),
    ]
    model, tool, _ = detail["steps"]
    assert model["text"] == "Checking." and model["stop_reason"] == "tool_use"
    assert tool["tool_use_id"] == "toolu_1" and tool["tool_input"] == {}
    assert json.loads(tool["result"]) == {"documents": []}  # what the model saw, in full


def test_runs_list_newest_first_and_an_unknown_run_404s() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    first = _run([_turn([_text("a")], "end_turn")])[0][-1].run_id
    second = _run([_turn([_text("b")], "end_turn")])[0][-1].run_id
    client = TestClient(app)
    assert [r["id"] for r in client.get("/api/agent/runs").json()] == [second, first]
    assert client.get("/api/agent/runs/999").status_code == 404

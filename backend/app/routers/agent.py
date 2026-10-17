"""Agent runs, streamed.  OWNER: Phase E, Commit 1.

Same SSE conventions as the brief and corpus chat (`routers/brief.py`): typed
frames, a `start` frame first, and a stream that ends without `done` is a
failure by construction. Two frames are new, because this is the first stream
in the app where the model does something other than write:

    start        {run_id, allowlist}
    token        {text}                     — visible text, as it is written
    tool_call    {iteration, id, name, input}
    tool_result  {iteration, id, name, is_error, error, chars, duration_ms}
    done         {run_id, status, iterations, usage, error}
    error        {run_id, message}

`done` carries EVERY terminal state — completed, cap_hit, max_tokens, refused —
because those are outcomes to show, not crashes. `error` is reserved for a run
that raised. The tool result's text is not streamed: the trace in
`agent_steps` holds it, and the UI needs to show that a tool ran, not re-render
what it returned.

Run history (1c) is two plain JSON reads of that trace: `GET /runs` (newest
first, no steps) and `GET /runs/{id}` (the run and every step, results in full).
"""

from collections.abc import Iterator
from dataclasses import asdict

from fastapi import APIRouter, HTTPException
from fastapi import status as http_status
from fastapi.responses import StreamingResponse

from app.config import get_settings
from app.models import AgentRunDetail, AgentRunOut, AgentRunRequest
from app.routers.brief import _frame
from app.services import agent, agent_tools

router = APIRouter(prefix="/api/agent", tags=["agent"])


def _frames(prompt: str, allowlist: list[str]) -> Iterator[str]:
    try:
        yield from _event_frames(prompt, allowlist)
    except Exception as exc:  # noqa: BLE001 — the 200 is already committed
        # Reached only when the loop raised before it could record a run (a
        # database without migration 0012, say); once a run exists, the loop
        # reports its own failures as a `Failed` event.
        yield _frame("error", {"run_id": None, "message": f"{type(exc).__name__}: {exc}"})


def _event_frames(prompt: str, allowlist: list[str]) -> Iterator[str]:
    for event in agent.run(prompt, allowlist=allowlist):
        match event:
            case agent.RunStarted(run_id=run_id):
                yield _frame("start", {"run_id": run_id, "allowlist": allowlist})
            case agent.Token(text=text):
                yield _frame("token", {"text": text})
            case agent.ToolCall():
                yield _frame(
                    "tool_call",
                    {
                        "iteration": event.iteration,
                        "id": event.tool_use_id,
                        "name": event.name,
                        "input": event.input,
                    },
                )
            case agent.ToolResult():
                payload = asdict(event)
                payload["id"] = payload.pop("tool_use_id")
                yield _frame("tool_result", payload)
            case agent.Done():
                yield _frame(
                    "done",
                    {
                        "run_id": event.run_id,
                        "status": event.status.value,
                        "iterations": event.iterations,
                        "usage": asdict(event.usage),
                        "error": event.error,
                    },
                )
            case agent.Failed():
                yield _frame("error", {"run_id": event.run_id, "message": event.message})


@router.post("/runs")
def start_run(payload: AgentRunRequest) -> StreamingResponse:
    if not get_settings().anthropic_configured:
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ANTHROPIC_API_KEY not configured — add an sk-ant- key to backend/.env",
        )
    # Interactive runs hold the write tools too (Commit 2): every write is a
    # row a person decides on, so nothing changes without them.
    allowlist = payload.allowlist if payload.allowlist is not None else list(agent_tools.ALL_TOOLS)
    unknown = sorted(set(allowlist) - set(agent_tools.TOOLS))
    if unknown or not allowlist:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"allowlist must name known tools; unknown: {unknown}",
        )

    return StreamingResponse(
        _frames(payload.prompt, allowlist),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


# ── run history (1c) ─────────────────────────────────────────────────────────


@router.get("/runs")
def list_runs() -> list[AgentRunOut]:
    return agent.list_runs()


@router.get("/runs/{run_id}")
def get_run(run_id: int) -> AgentRunDetail:
    run = agent.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="run")
    return run

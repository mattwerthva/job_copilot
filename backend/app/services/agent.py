"""The tool loop.

The first place in this app where the MODEL decides what happens next. Phase B
and C made one call and took back text or fields; here the model is handed a
menu of tools and a loop, and each turn it either asks for tools or says it is
done. Design: `requirements/012_phase_e_plan.md` Commit 1.

── the loop, and the four rules that make it valid ──────────────────────────
    for each iteration up to the cap:
        stream one turn with ONLY the allowlisted tool definitions
        stop_reason != "tool_use"  →  a terminal state, below
        append the assistant content WHOLE (tool_use + thinking blocks)
        run every tool_use; append ALL results in ONE user message
    the LAST iteration goes out with tool_choice none  →  an answer, as cap_hit

Every tool_use gets exactly one tool_result, matched by id, in the very next
user message — the API rejects anything else. A failing tool is still a result
(`agent_tools.dispatch` never raises), so the model can read the failure and
work around it rather than the run dying.

── every exit is a recorded state ───────────────────────────────────────────
end_turn → completed. max_tokens and refusal end the run WITHOUT running that
turn's tools: a tool_use cut off mid-input can still parse as a valid, partial
one. The cap is cap_hit, never completed — even though the forced last turn
now ends with an answer. Anything else, an API error included,
is error. A run whose consumer goes away mid-stream is closed as error too, so
no run stays `running` because a browser tab closed.

── a generator of events, with no HTTP in it ────────────────────────────────
`run()` yields typed events and knows nothing about SSE. The router turns them
into frames today; Commit 3's worker handler will drain the same generator
with nobody watching. Every step is written to `agent_steps` as it happens,
so a run that dies part way still leaves the trace up to that point.
"""

import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

import anthropic
from psycopg.types.json import Jsonb

from app import anthropic_client
from app.config import get_settings
from app.db import execute, query, query_one
from app.enums import AgentRunStatus, AgentStepKind
from app.models import AgentRunDetail, AgentRunOut, AgentStepOut
from app.services import agent_tools

SYSTEM_PROMPT = """\
You help a software engineer run their job search. You can read their pipeline \
tracker through the tools you have been given: the opportunities they are \
pursuing, the notes and transcripts of their conversations, the job \
descriptions, and their own background documents.

Read before you answer, and read only what the question needs. The tools go \
from broad to deep: list the pipeline, open the opportunities that matter, then \
read the specific notes or job description you need. Prefer a note's summary; \
read a transcript only when the exact words matter.

Ground every claim in what a tool returned. Cite notes by note_id. When the \
tracker does not answer something, say so rather than guessing, and do not \
infer a fact from the absence of one. Dates in the tracker are relative to the \
as_of date list_opportunities reports.

Before suggesting a follow-up, check whose turn it is. When ball_in_court is \
them, the person wrote last: judge the follow-up by days_since_outbound, not \
days_quiet, and if they wrote recently, say when a nudge would be due instead.

You cannot change the tracker. When you hold them, two tools put something in \
front of the person instead: propose_field_change for a field value a \
conversation states, and suggest_action for something they should do. Both wait \
for the person's decision. File one only when what you read supports it, and \
say in your answer what you filed.

Answer for the person, not about the process: what to do, and why, in plain \
prose with short lists where they help.
"""


# ── events ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RunStarted:
    run_id: int


@dataclass(frozen=True)
class Token:
    text: str


@dataclass(frozen=True)
class ToolCall:
    iteration: int
    tool_use_id: str
    name: str
    input: object


@dataclass(frozen=True)
class ToolResult:
    iteration: int
    tool_use_id: str
    name: str
    is_error: bool
    error: str | None
    chars: int
    duration_ms: int


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def plus(self, usage: object) -> "Usage":
        """Add one API response's usage. Missing counts are zero, not None."""
        return Usage(
            *(
                getattr(self, name) + (getattr(usage, name, None) or 0)
                for name in self.__dataclass_fields__
            )
        )


@dataclass(frozen=True)
class Done:
    """The run ended in a terminal state — including cap_hit, max_tokens and
    refused, which are outcomes to show, not exceptions."""

    run_id: int
    status: AgentRunStatus
    iterations: int
    usage: Usage = field(default_factory=Usage)
    error: str | None = None


@dataclass(frozen=True)
class Failed:
    """The run ended in `error` because something raised. Distinct from `Done`
    so a consumer cannot mistake a crash for an answer."""

    run_id: int
    message: str


Event = RunStarted | Token | ToolCall | ToolResult | Done | Failed


# ── persistence (the trace) ───────────────────────────────────────────────────


def _create_run(prompt: str, allowlist: Sequence[str], max_iterations: int, task_id) -> int:
    row = execute(
        """
        INSERT INTO agent_runs (task_id, prompt, allowlist, model, max_iterations)
        VALUES (%(task_id)s, %(prompt)s, %(allowlist)s, %(model)s, %(max_iterations)s)
        RETURNING id
        """,
        {
            "task_id": task_id,
            "prompt": prompt,
            "allowlist": list(allowlist),
            "model": get_settings().anthropic_model,
            "max_iterations": max_iterations,
        },
    )
    assert row is not None
    return row["id"]


def _record_model_step(
    run_id: int, seq: int, iteration: int, message, text: str, duration_ms: int
) -> None:
    usage = message.usage
    execute(
        """
        INSERT INTO agent_steps
            (run_id, seq, iteration, kind, duration_ms, stop_reason, text,
             input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens)
        VALUES
            (%(run_id)s, %(seq)s, %(iteration)s, %(kind)s, %(duration_ms)s, %(stop_reason)s,
             %(text)s, %(input)s, %(output)s, %(cache_read)s, %(cache_creation)s)
        """,
        {
            "run_id": run_id,
            "seq": seq,
            "iteration": iteration,
            "kind": AgentStepKind.MODEL.value,
            "duration_ms": duration_ms,
            "stop_reason": message.stop_reason,
            "text": text,
            "input": getattr(usage, "input_tokens", None),
            "output": getattr(usage, "output_tokens", None),
            "cache_read": getattr(usage, "cache_read_input_tokens", None),
            "cache_creation": getattr(usage, "cache_creation_input_tokens", None),
        },
    )


def _record_tool_step(
    run_id: int, seq: int, iteration: int, block, outcome: agent_tools.Outcome
) -> None:
    execute(
        """
        INSERT INTO agent_steps
            (run_id, seq, iteration, kind, duration_ms, tool_name, tool_use_id,
             tool_input, result, result_chars, is_error, error)
        VALUES
            (%(run_id)s, %(seq)s, %(iteration)s, %(kind)s, %(duration_ms)s, %(name)s,
             %(tool_use_id)s, %(input)s, %(result)s, %(chars)s, %(is_error)s, %(error)s)
        """,
        {
            "run_id": run_id,
            "seq": seq,
            "iteration": iteration,
            "kind": AgentStepKind.TOOL.value,
            "duration_ms": outcome.duration_ms,
            "name": block.name,
            "tool_use_id": block.id,
            "input": Jsonb(block.input),
            "result": outcome.content,
            "chars": len(outcome.content),
            "is_error": outcome.is_error,
            "error": outcome.error,
        },
    )


def _finish_run(
    run_id: int,
    status: AgentRunStatus,
    iterations: int,
    usage: Usage,
    final_text: str | None,
    error: str | None,
) -> None:
    """Write the terminal state. Guarded on `status = 'running'` so a run is
    finished exactly once, whichever exit path gets there first."""
    execute(
        """
        UPDATE agent_runs
        SET status = %(status)s, iterations = %(iterations)s,
            input_tokens = %(input)s, output_tokens = %(output)s,
            cache_read_input_tokens = %(cache_read)s,
            cache_creation_input_tokens = %(cache_creation)s,
            final_text = %(final_text)s, error = %(error)s, finished_at = now()
        WHERE id = %(id)s AND status = 'running'
        """,
        {
            "id": run_id,
            "status": status.value,
            "iterations": iterations,
            "input": usage.input_tokens,
            "output": usage.output_tokens,
            "cache_read": usage.cache_read_input_tokens,
            "cache_creation": usage.cache_creation_input_tokens,
            "final_text": final_text,
            "error": error,
        },
    )


def record_not_run(
    prompt: str, allowlist: Sequence[str], reason: str, *, task_id: int | None = None
) -> int:
    """A run decided against before any model call — recorded as one, with the
    reason, so it shows in run history rather than vanishing (026 S5)."""
    run_id = _create_run(prompt, allowlist, 0, task_id)
    _finish_run(run_id, AgentRunStatus.NOT_RUN, 0, Usage(), None, reason)
    return run_id


# ── reading the trace back (1c) ───────────────────────────────────────────────
#
# Beside the writes that produce the rows, so the shape written and the shape
# read live in one file.

#: Enough history to scan; older runs stay in the table.
RUN_LIST_LIMIT = 100


def list_runs(limit: int = RUN_LIST_LIMIT) -> list[AgentRunOut]:
    """Recent runs, newest first. No steps — the list is for choosing one."""
    rows = query(
        "SELECT * FROM agent_runs ORDER BY started_at DESC, id DESC LIMIT %(limit)s",
        {"limit": limit},
    )
    return [AgentRunOut(**row) for row in rows]


def get_run(run_id: int) -> AgentRunDetail | None:
    """One run with every step in the order it happened, tool results in full."""
    run = query_one("SELECT * FROM agent_runs WHERE id = %(id)s", {"id": run_id})
    if run is None:
        return None
    steps = query("SELECT * FROM agent_steps WHERE run_id = %(id)s ORDER BY seq", {"id": run_id})
    return AgentRunDetail(**run, steps=[AgentStepOut(**step) for step in steps])


#: The last call of a run is made with tools switched off, so a run that hits
#: the cap still ends with an answer from what it read. Measured reason: run 3
#: filed five suggestions, used its eighth and last call on a retry, and ended
#: with no answer at all (`requirements/012_phase_e_plan.md`, Commit 2).
#:
#: The cost: changing `tool_choice` invalidates the cached MESSAGE blocks (tools
#: and system stay cached), so that one call re-writes the conversation to the
#: cache. Paid only by runs that reach the cap — the ones that need it.
_ANSWER_NOW = {"type": "none"}
_OUT_OF_CALLS = (
    "You have no tool calls left in this run. Answer now from what you have "
    "read, and say plainly what you did not get to."
)

#: stop_reason → the terminal state it ends a run in. `tool_use` is absent on
#: purpose: it is the only reason that continues the loop.
_TERMINAL: dict[str, AgentRunStatus] = {
    "end_turn": AgentRunStatus.COMPLETED,
    "max_tokens": AgentRunStatus.MAX_TOKENS,
    "refusal": AgentRunStatus.REFUSED,
}


# ── the loop ──────────────────────────────────────────────────────────────────


def run(
    prompt: str,
    *,
    allowlist: Sequence[str] = agent_tools.READ_TOOLS,
    max_iterations: int | None = None,
    task_id: int | None = None,
    http_client=None,
) -> Iterator[Event]:
    """Run one agent task to a terminal state, yielding events as it goes.

    Ends with exactly one `Done` or one `Failed`. `allowlist` is the run's
    authority: only those tools are shown to the model, and `dispatch` refuses
    any other.
    """
    cap = max_iterations or get_settings().agent_max_iterations
    tools = agent_tools.definitions(allowlist)  # raises on an unknown name, before any spend
    run_id = _create_run(prompt, allowlist, cap, task_id)
    yield RunStarted(run_id)

    messages: list = [{"role": "user", "content": prompt}]
    usage = Usage()
    seq = 0
    iterations = 0
    text = ""
    finished = False

    def finish(status: AgentRunStatus, error: str | None = None) -> Done:
        nonlocal finished
        _finish_run(run_id, status, iterations, usage, text or None, error)
        finished = True
        return Done(run_id, status, iterations, usage, error)

    try:
        for iteration in range(1, cap + 1):
            iterations = iteration
            last = iteration == cap
            if last and iteration > 1:
                # Beside the results, in the same user message: a text block
                # after the tool_results is valid, a second user message is not.
                messages[-1]["content"].append({"type": "text", "text": _OUT_OF_CALLS})
            started = time.monotonic()
            parts: list[str] = []
            message = None
            for chunk in anthropic_client.stream_turn(
                system=SYSTEM_PROMPT,
                tools=tools,
                messages=messages,
                tool_choice=_ANSWER_NOW if last else None,
                http_client=http_client,
            ):
                if isinstance(chunk, str):
                    parts.append(chunk)
                    yield Token(chunk)
                else:
                    message = chunk
            if not isinstance(message, anthropic.types.Message):
                raise RuntimeError("the stream ended without a final message")

            text = "".join(parts)
            usage = usage.plus(message.usage)
            seq += 1
            _record_model_step(
                run_id, seq, iteration, message, text, int((time.monotonic() - started) * 1000)
            )

            reason = message.stop_reason
            if last and reason == "end_turn":
                # An answer, but one the cap forced: the model stopped because
                # it had to, not because it was done. Still never COMPLETED.
                yield finish(AgentRunStatus.CAP_HIT)
                return
            if reason in _TERMINAL:
                # max_tokens / refusal land here too: this turn's tool calls,
                # if any, are deliberately never dispatched.
                yield finish(_TERMINAL[reason])
                return
            calls = [block for block in message.content if block.type == "tool_use"]
            if reason != "tool_use" or not calls:
                yield finish(
                    AgentRunStatus.ERROR,
                    f"unexpected stop_reason {reason!r} with {len(calls)} tool calls",
                )
                return

            if last:
                # Asked for tools despite tool_choice none — not expected, but
                # running them would spend time on results the model never
                # reads, so they are traced only by the model step.
                yield finish(AgentRunStatus.CAP_HIT)
                return

            messages.append({"role": "assistant", "content": message.content})
            results = []
            for block in calls:
                yield ToolCall(iteration, block.id, block.name, block.input)
                outcome = agent_tools.dispatch(block.name, block.input, allowlist, run_id=run_id)
                seq += 1
                _record_tool_step(run_id, seq, iteration, block, outcome)
                yield ToolResult(
                    iteration,
                    block.id,
                    block.name,
                    outcome.is_error,
                    outcome.error,
                    len(outcome.content),
                    outcome.duration_ms,
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": outcome.content,
                        "is_error": outcome.is_error,
                    }
                )
            # ALL of the turn's results in ONE user message. Split across
            # several, the history teaches the model to stop calling in parallel.
            messages.append({"role": "user", "content": results})
    except Exception as exc:  # noqa: BLE001 — recorded as a terminal state, then reported
        message_text = f"{type(exc).__name__}: {exc}"
        _finish_run(run_id, AgentRunStatus.ERROR, iterations, usage, text or None, message_text)
        finished = True
        yield Failed(run_id, message_text)
    finally:
        # Reached without a terminal state only when the consumer stopped
        # iterating — a closed browser tab. The generator cannot yield here,
        # but it can still close the run so it does not read `running` forever.
        if not finished:
            _finish_run(
                run_id, AgentRunStatus.ERROR, iterations, usage, text or None, "consumer went away"
            )

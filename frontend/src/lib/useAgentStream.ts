// Agent-run streaming (Phase E, Commit 1b).
//
// Same transport as the brief and chat — `postSse` over a POST — but a
// different SHAPE of state. A chat answer is one growing string. An agent run is
// a FEED: text the model writes, then a tool it calls, then that tool's result,
// then more text, in the order the model chose. The point of this screen is to
// make that order visible, so the state is a list of items, not a string.
//
// WHY `useReducer` AND NOT A FEW `useState`s. Each SSE frame changes several
// things at once (a `tool_result` must find its `tool_call` by id and fill it
// in). Written as a pure `(state, action) → state` function, each frame's effect
// reads on its own and can't half-apply. It is the frontend twin of the
// backend loop's state machine: frames in, one state out.

import { useCallback, useReducer, useRef } from "react";

import type {
  AgentDoneFrame,
  AgentErrorFrame,
  AgentStartFrame,
  AgentToolCallFrame,
  AgentToolResultFrame,
} from "./api";
import { postSse } from "./stream";

export type AgentFeedItem =
  | { kind: "text"; text: string }
  /** `result` is null while the tool is running. */
  | { kind: "tool"; call: AgentToolCallFrame; result: AgentToolResultFrame | null };

export interface AgentRunState {
  phase: "idle" | "running" | "finished" | "error";
  runId: number | null;
  feed: AgentFeedItem[];
  /** Set on every terminal state the server reports — cap_hit included. */
  done: AgentDoneFrame | null;
  error: string | null;
}

type Action =
  | { type: "begin" }
  | { type: "start"; frame: AgentStartFrame }
  | { type: "token"; text: string }
  | { type: "tool_call"; frame: AgentToolCallFrame }
  | { type: "tool_result"; frame: AgentToolResultFrame }
  | { type: "done"; frame: AgentDoneFrame }
  | { type: "fail"; message: string }
  | { type: "cancelled" };

const initial: AgentRunState = { phase: "idle", runId: null, feed: [], done: null, error: null };

function reduce(state: AgentRunState, action: Action): AgentRunState {
  switch (action.type) {
    case "begin":
      return { ...initial, phase: "running" };
    case "start":
      return { ...state, runId: action.frame.run_id };
    case "token": {
      // Text continues the current paragraph unless a tool call came between —
      // then it is the model's next turn and starts a new item.
      const last = state.feed[state.feed.length - 1];
      if (last?.kind === "text") {
        const feed = [...state.feed];
        feed[feed.length - 1] = { kind: "text", text: last.text + action.text };
        return { ...state, feed };
      }
      return { ...state, feed: [...state.feed, { kind: "text", text: action.text }] };
    }
    case "tool_call":
      return {
        ...state,
        feed: [...state.feed, { kind: "tool", call: action.frame, result: null }],
      };
    case "tool_result":
      // Paired by tool_use id — the same correlation the API itself requires.
      return {
        ...state,
        feed: state.feed.map((item) =>
          item.kind === "tool" && item.call.id === action.frame.id
            ? { ...item, result: action.frame }
            : item,
        ),
      };
    case "done":
      return { ...state, phase: "finished", done: action.frame };
    case "fail":
      return { ...state, phase: "error", error: action.message };
    case "cancelled":
      return { ...state, phase: state.done ? "finished" : "idle" };
  }
}

export interface AgentStream extends AgentRunState {
  run: (prompt: string) => Promise<void>;
  cancel: () => void;
}

export function useAgentStream(): AgentStream {
  const [state, dispatch] = useReducer(reduce, initial);
  const abortRef = useRef<AbortController | null>(null);

  const cancel = useCallback(() => {
    // Closing the connection is enough: the server's generator stops and closes
    // the run as `error` ("consumer went away"), so nothing stays `running`.
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  const run = useCallback(
    async (prompt: string) => {
      cancel();
      const controller = new AbortController();
      abortRef.current = controller;
      dispatch({ type: "begin" });

      // The 200 was committed before the run finished, so "the stream ended"
      // and "the run ended" are different facts — only a done frame is the latter.
      let ended = false;
      try {
        for await (const frame of postSse("/api/agent/runs", { prompt }, controller.signal)) {
          switch (frame.event) {
            case "start":
              dispatch({ type: "start", frame: frame.data as AgentStartFrame });
              break;
            case "token":
              dispatch({ type: "token", text: (frame.data as { text: string }).text });
              break;
            case "tool_call":
              dispatch({ type: "tool_call", frame: frame.data as AgentToolCallFrame });
              break;
            case "tool_result":
              dispatch({ type: "tool_result", frame: frame.data as AgentToolResultFrame });
              break;
            case "done":
              ended = true;
              dispatch({ type: "done", frame: frame.data as AgentDoneFrame });
              break;
            case "error":
              ended = true;
              dispatch({ type: "fail", message: (frame.data as AgentErrorFrame).message });
              break;
          }
        }
        if (!ended) dispatch({ type: "fail", message: "the stream ended before the run did" });
      } catch (err) {
        if (controller.signal.aborted) {
          dispatch({ type: "cancelled" });
          return;
        }
        dispatch({ type: "fail", message: err instanceof Error ? err.message : String(err) });
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
      }
    },
    [cancel],
  );

  return { ...state, run, cancel };
}

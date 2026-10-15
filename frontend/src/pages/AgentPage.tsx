// Ask the agent (Phase E, Commit 1b).
//
// The first screen where the model decides what to read. Everything here is in
// service of making that visible: each tool call appears the moment the model
// makes it, with its input, and then its outcome — so "the agent looked at the
// pipeline, opened two opportunities, read one summary" is something you watch
// happen rather than something you take on trust.
//
// Two rules worth keeping:
//
// 1. A RUN THAT DID NOT COMPLETE NEVER LOOKS LIKE ONE THAT DID. cap_hit,
//    max_tokens and refused are shown as warnings directly under the answer,
//    because the text above them is partial. This is the UI half of the
//    backend's "cap_hit is never folded into completed".
//
// 2. THE TOOL'S TEXT IS NOT SHOWN, only that it ran, how big the result was and
//    how long it took. The full result is in `agent_steps` for diagnosis; on
//    this screen it would bury the answer under the material it was built from.
//
// OWNER: Phase E — do not edit from other screens.

import { useRef, useState } from "react";

import Markdown from "../components/Markdown";
import type { AgentDoneFrame, AgentToolCallFrame, AgentToolResultFrame } from "../lib/api";
import type { AgentRunStatus } from "../lib/enums";
import { useAgentStream } from "../lib/useAgentStream";

const THIS_WEEK = "What should I do this week?";
const INTERVIEW_PREP = "Prep me for my next interview with ";

export default function AgentPage() {
  const agent = useAgentStream();
  const [draft, setDraft] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const running = agent.phase === "running";

  function submit(prompt: string) {
    if (!prompt.trim() || running) return;
    void agent.run(prompt.trim());
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <div>
        <h1 className="text-lg font-semibold">Agent</h1>
        <p className="text-sm text-slate-600">
          The model reads the tracker through tools — the pipeline list, one opportunity, one
          note, a job description, your profile, or a search — and chooses which to call. Each
          call appears below as it happens.
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={running}
          onClick={() => {
            setDraft(THIS_WEEK);
            submit(THIS_WEEK);
          }}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-50"
        >
          {THIS_WEEK}
        </button>
        <button
          type="button"
          disabled={running}
          onClick={() => {
            // Needs a name, so it fills the box rather than running.
            setDraft(INTERVIEW_PREP);
            inputRef.current?.focus();
          }}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-50"
        >
          Prep me for an interview…
        </button>
      </div>

      <form
        className="space-y-2"
        onSubmit={(e) => {
          e.preventDefault();
          submit(draft);
        }}
      >
        <textarea
          ref={inputRef}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            // Enter runs, Shift+Enter is a newline — the chat convention.
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit(draft);
            }
          }}
          rows={2}
          placeholder="Ask about your pipeline…"
          className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        />
        <div className="flex gap-2">
          <button
            type="submit"
            disabled={running || !draft.trim()}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
          >
            {running ? "Running…" : "Run"}
          </button>
          {running && (
            <button
              type="button"
              onClick={agent.cancel}
              className="rounded-md border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-100"
            >
              Stop
            </button>
          )}
        </div>
      </form>

      {agent.feed.length > 0 && (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
          {agent.feed.map((item, i) =>
            item.kind === "text" ? (
              <div key={i}>
                <Markdown>{item.text}</Markdown>
              </div>
            ) : (
              <ToolRow key={item.call.id} call={item.call} result={item.result} />
            ),
          )}
          {running && <p className="text-xs text-slate-400">working…</p>}
        </div>
      )}

      {agent.error && (
        <p className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
          Run failed: {agent.error}
        </p>
      )}
      {agent.done && <RunSummary done={agent.done} />}
    </div>
  );
}

function ToolRow({
  call,
  result,
}: {
  call: AgentToolCallFrame;
  result: AgentToolResultFrame | null;
}) {
  const input = JSON.stringify(call.input);
  return (
    <div className="flex items-baseline gap-2 rounded-md bg-slate-50 px-2 py-1 font-mono text-xs">
      <span className="text-slate-400">{call.iteration}</span>
      <span className="font-semibold text-slate-800">{call.name}</span>
      {input !== "{}" && <span className="truncate text-slate-500">{input}</span>}
      <span className="ml-auto shrink-0">
        {result === null ? (
          <span className="text-slate-400">running…</span>
        ) : result.is_error ? (
          <span className="text-red-700" title={`${result.chars} chars`}>
            ✗ {result.error}
          </span>
        ) : (
          <span className="text-emerald-700">
            ✓ {result.chars.toLocaleString()} chars · {result.duration_ms} ms
          </span>
        )}
      </span>
    </div>
  );
}

/** How each terminal state reads. Everything but `completed` warns that the
 *  text above is not a finished answer. */
const STATUS_NOTE: Record<AgentRunStatus, { tone: string; text: string }> = {
  completed: { tone: "text-emerald-800 bg-emerald-50", text: "Completed." },
  cap_hit: {
    tone: "text-amber-900 bg-amber-50",
    text: "Stopped at the iteration cap while still reading — the answer above is partial.",
  },
  max_tokens: {
    tone: "text-amber-900 bg-amber-50",
    text: "Cut off at the output limit — the answer above is incomplete.",
  },
  refused: { tone: "text-red-800 bg-red-50", text: "The model declined this request." },
  error: { tone: "text-red-800 bg-red-50", text: "The run ended in an error." },
  running: { tone: "text-slate-700 bg-slate-50", text: "Still running." },
};

function RunSummary({ done }: { done: AgentDoneFrame }) {
  const note = STATUS_NOTE[done.status];
  const { usage } = done;
  return (
    <div className={`rounded-md px-3 py-2 text-sm ${note.tone}`}>
      <p>
        {note.text}
        {done.error ? ` (${done.error})` : ""}
      </p>
      <p className="mt-1 text-xs opacity-80">
        run {done.run_id} · {done.iterations} model call{done.iterations === 1 ? "" : "s"} ·{" "}
        {usage.input_tokens.toLocaleString()} in + {usage.cache_read_input_tokens.toLocaleString()}{" "}
        cached + {usage.cache_creation_input_tokens.toLocaleString()} cache-written ·{" "}
        {usage.output_tokens.toLocaleString()} out
      </p>
    </div>
  );
}

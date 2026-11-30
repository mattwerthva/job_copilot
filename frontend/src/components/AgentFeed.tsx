// The agent run feed — shared by the live stream and the run history (Phase E).
//
// One renderer for both, on purpose: a replayed run should look exactly like it
// did live, so a past run can be read the same way it was watched. History
// adds two things the live stream does not have: the text of each tool result
// (expandable — "what did the model actually see?") and a line per model call
// with its tokens, which is where a run's cost curve becomes visible.

import Markdown from "./Markdown";
import type {
  AgentDoneFrame,
  AgentStep,
  AgentToolCallFrame,
  AgentToolResultFrame,
} from "../lib/api";
import type { AgentRunStatus } from "../lib/enums";

export type FeedItem =
  | { kind: "text"; text: string }
  /** `result` is null while the tool is running; `resultText` only in history. */
  | {
      kind: "tool";
      call: AgentToolCallFrame;
      result: AgentToolResultFrame | null;
      resultText?: string | null;
    }
  /** History only: one model call and what it cost. */
  | { kind: "model"; step: AgentStep };

export function AgentFeed({ items, running = false }: { items: FeedItem[]; running?: boolean }) {
  if (items.length === 0 && !running) return null;
  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
      {items.map((item, i) => {
        if (item.kind === "text") {
          return (
            <div key={i}>
              <Markdown>{item.text}</Markdown>
            </div>
          );
        }
        if (item.kind === "model") return <ModelRow key={i} step={item.step} />;
        return (
          <ToolRow
            key={item.call.id}
            call={item.call}
            result={item.result}
            resultText={item.resultText}
          />
        );
      })}
      {running && <p className="text-xs text-slate-400">working…</p>}
    </div>
  );
}

function ToolRow({
  call,
  result,
  resultText,
}: {
  call: AgentToolCallFrame;
  result: AgentToolResultFrame | null;
  resultText?: string | null;
}) {
  const input = JSON.stringify(call.input);
  const row = (
    <span className="flex w-full items-baseline gap-2">
      <span className="text-slate-400">{call.iteration}</span>
      <span className="font-semibold text-slate-800">{call.name}</span>
      {input !== "{}" && <span className="truncate text-slate-500">{input}</span>}
      <span className="ml-auto shrink-0">
        {result === null ? (
          <span className="text-slate-400">running…</span>
        ) : result.is_error ? (
          <span className="text-red-700">✗ {result.error}</span>
        ) : (
          <span className="text-emerald-700">
            ✓ {result.chars.toLocaleString()} chars · {result.duration_ms} ms
          </span>
        )}
      </span>
    </span>
  );

  // <details> is the browser's own disclosure widget: expand/collapse with no
  // React state, keyboard-accessible for free.
  if (resultText) {
    return (
      <details className="rounded-md bg-slate-50 px-2 py-1 font-mono text-xs">
        <summary className="cursor-pointer list-none">{row}</summary>
        <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-words text-slate-700">
          {prettyJson(resultText)}
        </pre>
      </details>
    );
  }
  return <div className="rounded-md bg-slate-50 px-2 py-1 font-mono text-xs">{row}</div>;
}

/** Tool results are JSON strings; indent them for reading, else show as is. */
function prettyJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function ModelRow({ step }: { step: AgentStep }) {
  const n = (v: number | null) => (v ?? 0).toLocaleString();
  return (
    <p className="font-mono text-[11px] text-slate-400">
      model call {step.iteration} · {step.stop_reason} · {n(step.cache_read_input_tokens)} cached ·{" "}
      {n(step.cache_creation_input_tokens)} written · {n(step.input_tokens)} uncached ·{" "}
      {n(step.output_tokens)} out · {(step.duration_ms / 1000).toFixed(1)}s
    </p>
  );
}

/** How each terminal state reads. Everything but `completed` warns that the
 *  text above is not a finished answer. */
const STATUS_NOTE: Record<AgentRunStatus, { tone: string; text: string }> = {
  completed: { tone: "text-emerald-800 bg-emerald-50", text: "Completed." },
  cap_hit: {
    tone: "text-amber-900 bg-amber-50",
    text: "Ran out of model calls — the answer above is from what it had read so far, and may be incomplete.",
  },
  max_tokens: {
    tone: "text-amber-900 bg-amber-50",
    text: "Cut off at the output limit — the answer above is incomplete.",
  },
  refused: { tone: "text-red-800 bg-red-50", text: "The model declined this request." },
  error: { tone: "text-red-800 bg-red-50", text: "The run ended in an error." },
  running: { tone: "text-slate-700 bg-slate-50", text: "Still running." },
  not_run: { tone: "text-slate-700 bg-slate-50", text: "Did not run — no model call was made." },
};

export function StatusChip({ status }: { status: AgentRunStatus }) {
  return (
    <span className={`rounded-full px-2 py-0.5 text-[11px] ${STATUS_NOTE[status].tone}`}>
      {status.replace("_", " ")}
    </span>
  );
}

export function RunSummary({ done }: { done: AgentDoneFrame }) {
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

/**
 * Rebuild a feed from stored steps. Steps are in `seq` order, which is the
 * order they happened: a model call's text came before the tool calls it
 * asked for, so text, then its model line, then its tools — as it was watched.
 */
export function stepsToFeed(steps: AgentStep[]): FeedItem[] {
  const items: FeedItem[] = [];
  for (const step of steps) {
    if (step.kind === "model") {
      if (step.text) items.push({ kind: "text", text: step.text });
      items.push({ kind: "model", step });
    } else {
      const id = step.tool_use_id ?? `step-${step.seq}`;
      items.push({
        kind: "tool",
        call: {
          iteration: step.iteration,
          id,
          name: step.tool_name ?? "?",
          input: step.tool_input ?? {},
        },
        result: {
          iteration: step.iteration,
          id,
          name: step.tool_name ?? "?",
          is_error: step.is_error ?? false,
          error: step.error,
          chars: step.result_chars ?? 0,
          duration_ms: step.duration_ms,
        },
        resultText: step.result,
      });
    }
  }
  return items;
}

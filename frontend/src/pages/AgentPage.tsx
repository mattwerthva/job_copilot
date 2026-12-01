// Ask the agent (Phase E, Commit 1b).
//
// The first screen where the model decides what to read. Everything here is in
// service of making that visible: each tool call appears the moment the model
// makes it, with its input, and then its outcome — so "the agent looked at the
// pipeline, opened two opportunities, read one summary" is something you watch
// happen rather than something you take on trust.
//
// Rules worth keeping:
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
// 3. HISTORY REPLAYS, IT DOES NOT RE-RUN (1c). Every run is already traced in
//    `agent_runs` / `agent_steps`; picking one rebuilds its feed from the stored
//    steps — same renderer as the live stream — plus what live hides: each tool
//    result's text, and each model call's tokens. Nothing is spent to look back.
//
// 4. WHAT A RUN FILES IS DECIDED HERE TOO (Commit 2). Suggestions from any run
//    are listed below the feed; field proposals go to the opportunity's own
//    proposal queue, where the before → after diff lives.
//
// 5. THE SWEEP IS NOT A STREAM (026 S6). "Run sweep" queues a worker task —
//    the same path `cron` takes — and `SweepBar` polls it. Its run appears in
//    history like any other, because it is one.
//

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { AgentFeed, RunSummary, StatusChip, stepsToFeed } from "../components/AgentFeed";
import SuggestionsPanel from "../components/SuggestionsPanel";
import SweepBar from "../components/SweepBar";
import { getAgentRun, listAgentRuns, queryKeys, type AgentRun } from "../lib/api";
import { useAgentStream } from "../lib/useAgentStream";

const THIS_WEEK = "What should I do this week?";
const INTERVIEW_PREP = "Prep me for my next interview with ";
// The status brief (026 S2). Saved here rather than given its own endpoint:
// it is a prompt over `review_pipeline`, and its answer is already stored,
// dated, in run history. Asks the model to SAY what is owed, not file it —
// filing is the sweep's job, and keeping the brief read-only keeps it cheap.
const STATUS_BRIEF =
  "Give me a status brief. For every role in interviewing: the last step, the next " +
  "steps, what to prepare, and whether a follow-up is owed and by whom. Then screening, " +
  "applied and bookmark in less detail — one line each, and only the ones that need " +
  "something. End with the three things that matter most across the whole group. " +
  "Say what is owed; do not file suggestions or proposals.";

export default function AgentPage() {
  const agent = useAgentStream();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState("");
  /** A past run being replayed; null shows the live run. */
  const [viewing, setViewing] = useState<number | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const running = agent.phase === "running";

  const runs = useQuery({ queryKey: queryKeys.agentRuns, queryFn: listAgentRuns });

  // A new run appears in the history once it starts, and again with its final
  // status once it ends. Refetching on those two transitions keeps the list
  // honest without polling.
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.agentRuns });
    // A run can file suggestions and proposals (Commit 2); its end is when
    // they are all in.
    if (agent.phase !== "running") {
      void queryClient.invalidateQueries({ queryKey: queryKeys.suggestions() });
    }
  }, [queryClient, agent.runId, agent.phase]);

  function submit(prompt: string) {
    if (!prompt.trim() || running) return;
    setViewing(null);
    void agent.run(prompt.trim());
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
      <div className="min-w-0 space-y-4">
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
              setDraft(STATUS_BRIEF);
              submit(STATUS_BRIEF);
            }}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-50"
          >
            Status brief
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

        {/* The sweep (026 S6) is queued for the worker, not streamed here; its
            run joins the history, and "run N" replays it like any other. */}
        <SweepBar onView={setViewing} />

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

        {viewing !== null ? (
          <PastRun runId={viewing} onClose={() => setViewing(null)} />
        ) : (
          <>
            <AgentFeed items={agent.feed} running={running} />
            {agent.error && (
              <p className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
                Run failed: {agent.error}
              </p>
            )}
            {agent.done && <RunSummary done={agent.done} />}
          </>
        )}

        {/* Pipeline-wide: one run can file for several opportunities, and
            deciding here beats visiting each. */}
        <SuggestionsPanel />
      </div>

      {/* Left on wide screens, like Chat's thread list; after the run on narrow
          ones, where the run is what you came for. */}
      <aside className="space-y-2 lg:order-first">
        <h2 className="text-sm font-semibold text-slate-700">History</h2>
        {runs.data?.length === 0 && <p className="text-xs text-slate-500">No runs yet.</p>}
        <ul className="space-y-1">
          {runs.data?.map((run) => (
            <li key={run.id}>
              <HistoryEntry
                run={run}
                selected={run.id === viewing}
                onSelect={() => setViewing(run.id)}
              />
            </li>
          ))}
        </ul>
      </aside>
    </div>
  );
}

function HistoryEntry({
  run,
  selected,
  onSelect,
}: {
  run: AgentRun;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`w-full rounded-md border px-2 py-1.5 text-left text-xs ${
        selected ? "border-slate-900 bg-white" : "border-slate-200 bg-white hover:bg-slate-100"
      }`}
    >
      <span className="line-clamp-2 text-slate-800">{run.prompt}</span>
      <span className="mt-1 flex items-center gap-2 text-slate-500">
        <StatusChip status={run.status} />
        <span>{new Date(run.started_at).toLocaleString()}</span>
        <span className="ml-auto">{run.iterations} calls</span>
      </span>
    </button>
  );
}

function PastRun({ runId, onClose }: { runId: number; onClose: () => void }) {
  const detail = useQuery({
    queryKey: queryKeys.agentRun(runId),
    queryFn: () => getAgentRun(runId),
  });
  const run = detail.data;
  if (detail.isLoading) return <p className="text-sm text-slate-500">Loading run {runId}…</p>;
  if (!run) return <p className="text-sm text-red-700">Could not load run {runId}.</p>;

  return (
    <div className="space-y-3">
      <div className="flex items-baseline gap-2 text-sm">
        <span className="font-medium">Run {run.id}</span>
        <span className="truncate text-slate-600">“{run.prompt}”</span>
        <button
          type="button"
          onClick={onClose}
          className="ml-auto shrink-0 text-xs text-slate-500 underline underline-offset-2"
        >
          back to live
        </button>
      </div>
      <AgentFeed items={stepsToFeed(run.steps)} />
      {run.status !== "running" && (
        <RunSummary
          done={{
            run_id: run.id,
            status: run.status,
            iterations: run.iterations,
            usage: {
              input_tokens: run.input_tokens,
              output_tokens: run.output_tokens,
              cache_read_input_tokens: run.cache_read_input_tokens,
              cache_creation_input_tokens: run.cache_creation_input_tokens,
            },
            error: run.error,
          }}
        />
      )}
    </div>
  );
}

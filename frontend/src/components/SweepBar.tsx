// "Run sweep" — the pipeline sweep's on-demand trigger (026 S6).
//
// The sweep is the UNATTENDED path, so this button does not run it: it queues
// one task (`POST /agent/sweep`) and the worker runs it exactly as it would
// from `cron`, under its lease and its daily spend limit. Running it here as a
// stream would prove the prompt but not the path that runs at night.
//
// So, like "Sync now" on the Mail page, this bar polls the task until the
// worker has taken it and finished:
//
//   pending  — queued; the worker has not claimed it (slow, or not running)
//   running  — claimed; its agent run is in history once it has started
//   done     — finished. `not_run` (stale mail, nothing due) is still `done`:
//              the run in history says which
//   failed   — the run ended in error; `task_error` says why
//
// Fast polling only while pending or running. Idle, it checks once a minute,
// so a sweep that `cron` started shows up on a page left open.

import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { getSweep, queryKeys, requestSweep } from "../lib/api";

export default function SweepBar({ onView }: { onView: (runId: number) => void }) {
  const queryClient = useQueryClient();

  const statusQuery = useQuery({
    queryKey: queryKeys.sweep,
    queryFn: getSweep,
    refetchInterval: (query) => {
      const s = query.state.data?.task_status;
      return s === "pending" || s === "running" ? 3_000 : 60_000;
    },
  });

  const requestMutation = useMutation({
    mutationFn: requestSweep,
    onSuccess: (status) => queryClient.setQueryData(queryKeys.sweep, status),
  });

  const status = statusQuery.data;
  const live = status?.task_status === "pending" || status?.task_status === "running";

  // The run appears in history when it starts and changes status when it
  // ends; what it filed is in once it ends. Refetch on both transitions.
  const runId = status?.run_id ?? null;
  const taskStatus = status?.task_status ?? null;
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.agentRuns });
    if (taskStatus === "done" || taskStatus === "failed") {
      void queryClient.invalidateQueries({ queryKey: queryKeys.suggestions() });
      if (runId !== null) void queryClient.invalidateQueries({ queryKey: queryKeys.agentRun(runId) });
    }
  }, [queryClient, runId, taskStatus]);

  if (!status) return null;

  const spent = status.started_today >= status.daily_limit;

  return (
    <div className="space-y-1 rounded-md border border-slate-200 bg-white px-3 py-2 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-slate-600">
          {status.task_status === null && <span>No sweep has run yet.</span>}
          {status.task_status === "pending" && <span>Sweep queued — waiting for the worker…</span>}
          {status.task_status === "running" && <span>Sweeping…</span>}
          {status.task_status === "done" && status.updated_at && (
            <span>Last sweep {new Date(status.updated_at).toLocaleString()}</span>
          )}
          {status.task_status === "failed" && (
            <span className="text-amber-800" title={status.task_error ?? undefined}>
              Last sweep failed: {status.task_error}
            </span>
          )}
          {runId !== null && (
            <button
              type="button"
              onClick={() => onView(runId)}
              className="ml-2 text-xs text-slate-500 underline underline-offset-2"
            >
              run {runId}
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={() => requestMutation.mutate()}
          disabled={live || spent || requestMutation.isPending}
          title="Queue one sweep for the worker: rule-picked roles, read and judged by the agent, follow-ups filed as suggestions below."
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:cursor-not-allowed disabled:bg-slate-400"
        >
          {live ? "Sweeping…" : "Run sweep"}
        </button>
      </div>
      <p className="text-xs text-slate-500">
        {status.started_today} of {status.daily_limit} sweeps today
        {spent && " — the limit resets at midnight"}
      </p>
      {requestMutation.isError && (
        <p className="text-xs text-red-700">{requestMutation.error.message}</p>
      )}
    </div>
  );
}

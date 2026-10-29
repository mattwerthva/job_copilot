// Gmail sync status and "Sync now" (ingest I3b).
//
// The sync runs on the WORKER, never in a request: a backfill takes minutes.
// So "Sync now" only marks a sync owed (`POST /gmail/sync` sets
// `last_started_at` to NULL) and this bar polls the `sync_state` row until the
// worker has picked it up and finished. The row says which phase it is in:
//
//   queued   — last_started_at is NULL: owed, the worker has not taken it yet
//   running  — started after the last success, and no error since it started
//   failed   — last_error is set (a start clears it, so this is the latest run)
//   idle     — otherwise; last_summary is what the last success did
//
// Polling only while queued or running: once idle, the 15-minute schedule is
// the worker's business, and a page left open should not ask every few seconds.

import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getGmailSync, queryKeys, requestGmailSync, type GmailSyncStatus } from "../lib/api";

type Phase = "queued" | "running" | "failed" | "idle";

export function syncPhase(s: GmailSyncStatus): Phase {
  if (s.last_error) return "failed";
  if (!s.last_started_at) return "queued";
  // Compared as instants, not strings: two ISO renderings of one moment can differ.
  if (!s.last_success_at || Date.parse(s.last_success_at) < Date.parse(s.last_started_at)) {
    return "running";
  }
  return "idle";
}

function ago(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString();
}

/** The counts that say something to a person, in the order they happen. */
function summaryLine(sum: Record<string, number>): string {
  const parts = [
    sum.new !== undefined && `${sum.new} new`,
    sum.matched !== undefined && `${sum.matched} matched`,
    sum.unrouted !== undefined && `${sum.unrouted} unrouted`,
    sum.rerouted ? `${sum.rerouted} rerouted` : null,
  ].filter(Boolean);
  return parts.join(" · ");
}

export default function GmailSyncBar() {
  const queryClient = useQueryClient();

  const statusQuery = useQuery({
    queryKey: queryKeys.gmailSync,
    queryFn: getGmailSync,
    // A function of the data: poll while the worker owes or runs a sync.
    refetchInterval: (query) => {
      const data = query.state.data;
      const phase = data ? syncPhase(data) : "idle";
      return phase === "queued" || phase === "running" ? 3_000 : false;
    },
  });

  const requestMutation = useMutation({
    mutationFn: requestGmailSync,
    onSuccess: (status) => queryClient.setQueryData(queryKeys.gmailSync, status),
  });

  // A finished sync may have routed or added mail: refetch what shows it.
  const lastSuccess = statusQuery.data?.last_success_at;
  useEffect(() => {
    if (lastSuccess) queryClient.invalidateQueries({ queryKey: queryKeys.triage });
  }, [lastSuccess, queryClient]);

  const status = statusQuery.data;
  if (!status) return null;

  if (!status.connected) {
    return (
      <p className="rounded-md bg-slate-100 px-3 py-2 text-sm text-slate-600">
        Gmail isn't connected. Run{" "}
        <code className="rounded bg-slate-200 px-1">make google-auth</code>, then restart{" "}
        <code className="rounded bg-slate-200 px-1">make dev</code> so the worker sees the token.
      </p>
    );
  }

  const phase = syncPhase(status);
  const busy = phase === "queued" || phase === "running";

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 bg-white px-3 py-2 text-sm">
      <div className="text-slate-600">
        {phase === "queued" && <span>Sync requested — waiting for the worker…</span>}
        {phase === "running" && <span>Syncing…</span>}
        {phase === "failed" && (
          <span className="text-amber-800" title={status.last_error ?? undefined}>
            Last sync failed: {status.last_error}
          </span>
        )}
        {phase === "idle" && status.last_success_at && (
          <span>
            Synced {ago(status.last_success_at)}
            {summaryLine(status.last_summary) && (
              <span className="text-slate-400"> — {summaryLine(status.last_summary)}</span>
            )}
          </span>
        )}
      </div>
      <button
        type="button"
        onClick={() => requestMutation.mutate()}
        disabled={busy || requestMutation.isPending}
        className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:cursor-not-allowed disabled:bg-slate-400"
      >
        {busy ? "Syncing…" : "Sync now"}
      </button>
    </div>
  );
}

// Sync (Granola) — "Sync now" + the unassigned-meeting inbox (PRD §7C).
//
// Sync semantics are contractual (see PRD §8):
//  - `update_available` (shown as "Updated") means sync APPLIED a newer upstream
//    version to the Granola-owned columns — title, summary, occurred_at,
//    attendees, transcript. There is no "pull update" action because there is
//    nothing left to pull; the badge is a marker that it happened, and it clears
//    itself on the next sync. Your attach / dismiss / contact choices are never
//    touched by a refresh.
//  - Re-running sync is idempotent — running it twice should look boring, not
//    duplicate the inbox (the query is simply invalidated + refetched). That is
//    also what makes the lookback dial safe: a wider window just re-reads notes
//    we already have, it never re-opens attached or dismissed ones.
//  - `POST /granola/sync` always returns 200, even with no API key configured
//    (`skipped_reason` set, `items` empty) — that's rendered as a clear
//    "Granola not configured" state, never as an error.


import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  attachNote,
  dismissNote,
  getGranolaInbox,
  getHealth,
  listOpportunities,
  queryKeys,
  syncGranola,
  type GranolaSyncResult,
  type NoteAttachRequest,
} from "../lib/api";
import { SYNC_LOOKBACKS, SYNC_LOOKBACK_LABELS, type SyncLookback } from "../lib/enums";
import SyncInboxList from "../components/SyncInboxList";
import { ALL_OPPORTUNITIES } from "../lib/mail";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  return error instanceof Error ? error.message : "Something went wrong.";
}

export default function SyncPage() {
  const queryClient = useQueryClient();
  const [lastSyncResult, setLastSyncResult] = useState<GranolaSyncResult | null>(null);
  const [lookback, setLookback] = useState<SyncLookback>("since_last_sync");

  const healthQuery = useQuery({ queryKey: queryKeys.health, queryFn: getHealth });

  const inboxQuery = useQuery({
    queryKey: queryKeys.inbox(),
    queryFn: () => getGranolaInbox(),
  });

  const opportunitiesQuery = useQuery({
    queryKey: queryKeys.opportunities(ALL_OPPORTUNITIES),
    // include_reference: profile notes get filed under the reference
    // opportunity, so the picker must offer it even though the pipeline grid
    // and funnel hide it. include_terminal: notes keep arriving about a role
    // after it ends.
    queryFn: () => listOpportunities(ALL_OPPORTUNITIES),
  });

  const syncMutation = useMutation({
    mutationFn: () => syncGranola({ lookback }),
    onSuccess: (result) => {
      setLastSyncResult(result);
      queryClient.invalidateQueries({ queryKey: queryKeys.inbox() });
    },
  });

  const attachMutation = useMutation({
    mutationFn: ({ id, body }: { id: number; body: NoteAttachRequest }) => attachNote(id, body),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.inbox() });
      queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(result.opportunity.id) });
      if (result.created_opportunity) {
        queryClient.invalidateQueries({ queryKey: ["opportunities"] });
        queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
        // The new opportunity may have created a new POC — refresh the typeahead.
        queryClient.invalidateQueries({ queryKey: queryKeys.contacts });
      }
    },
  });

  const dismissMutation = useMutation({
    mutationFn: (id: number) => dismissNote(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.inbox() });
    },
  });

  const granolaNotConfigured =
    healthQuery.data?.granola_configured === false || Boolean(lastSyncResult?.skipped_reason);

  const inboxData = inboxQuery.data;
  const opportunities = opportunitiesQuery.data ?? [];

  return (
    <section>
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Sync</h1>
          <p className="mt-1 text-sm text-slate-500">
            Pull recorded meetings from Granola, then attach them to an opportunity.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => syncMutation.mutate()}
            disabled={syncMutation.isPending}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:bg-slate-400"
          >
            {syncMutation.isPending ? "Syncing..." : "Sync now"}
          </button>
          <label className="flex items-center gap-2 text-sm text-slate-500">
            looking back
            <select
              value={lookback}
              onChange={(event) => setLookback(event.target.value as SyncLookback)}
              disabled={syncMutation.isPending}
              className="rounded-md border border-slate-300 px-2 py-1.5 text-sm text-slate-700 disabled:cursor-not-allowed disabled:bg-slate-100"
            >
              {SYNC_LOOKBACKS.map((option) => (
                <option key={option} value={option}>
                  {SYNC_LOOKBACK_LABELS[option]}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      {syncMutation.isError && (
        <p className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Sync failed: {errorMessage(syncMutation.error)}
        </p>
      )}

      {granolaNotConfigured && (
        <p className="mt-3 rounded-md bg-slate-100 px-3 py-2 text-sm text-slate-600">
          Granola isn't configured
          {lastSyncResult?.skipped_reason ? ` (${lastSyncResult.skipped_reason})` : ""}. Set{" "}
          <code className="rounded bg-slate-200 px-1">GRANOLA_API_KEY</code> on the backend, then
          sync again.
        </p>
      )}

      {lastSyncResult && !lastSyncResult.skipped_reason && (
        <p className="mt-3 rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
          Synced {lastSyncResult.fetched} item{lastSyncResult.fetched === 1 ? "" : "s"} —{" "}
          {lastSyncResult.new_count} new, {lastSyncResult.update_available_count} updated,{" "}
          {lastSyncResult.up_to_date_count} up to date.
        </p>
      )}

      <div className="mt-6 flex items-center justify-between">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Inbox — unassigned meetings
        </h2>
      </div>

      <div className="mt-3">
        {inboxQuery.isLoading && <p className="text-sm text-slate-500">Loading inbox...</p>}
        {inboxQuery.isError && (
          <p className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
            Couldn't load the inbox: {errorMessage(inboxQuery.error)}
          </p>
        )}
        {inboxData && (
          <SyncInboxList
            items={inboxData}
            opportunities={opportunities}
            onAttach={(item, opportunityId) =>
              attachMutation.mutate({ id: item.id, body: { opportunity_id: opportunityId } })
            }
            onCreateNew={(item, draft) =>
              attachMutation.mutate({
                id: item.id,
                body: {
                  new_opportunity: {
                    // Blank company → no employer, not a placeholder row.
                    company_name: draft.company_name || undefined,
                    poc_name: draft.poc_name,
                    job_title: draft.job_title || undefined,
                  },
                },
              })
            }
            onDismiss={(item) => dismissMutation.mutate(item.id)}
            isAttachPending={(itemId) =>
              attachMutation.isPending && attachMutation.variables?.id === itemId
            }
            isDismissPending={(itemId) =>
              dismissMutation.isPending && dismissMutation.variables === itemId
            }
          />
        )}
        {attachMutation.isError && (
          <p className="mt-2 text-sm text-red-700">
            Attach failed: {errorMessage(attachMutation.error)}
          </p>
        )}
        {dismissMutation.isError && (
          <p className="mt-2 text-sm text-red-700">
            Dismiss failed: {errorMessage(dismissMutation.error)}
          </p>
        )}
      </div>
    </section>
  );
}

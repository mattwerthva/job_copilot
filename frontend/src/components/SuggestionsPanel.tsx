// Agent suggestions — the decision queue for what the agent files (Phase E, Commit 2).
//
// The agent's `suggest_action` tool puts a row here; nothing else happens until
// a person decides. "Done" on a status change WRITES the status, through the
// same service call as the status dropdown; on a follow-up or prep it only
// records that it was handled. "Dismiss" writes nothing but the decision —
// which is the memory that stops the same suggestion coming back until
// something new happens on the opportunity.
//
// Two placements, one component: on an opportunity's page (its own
// suggestions) and on /agent (the whole pipeline's, since one run can file
// across several opportunities). Like ProposalsPanel, it renders nothing when
// nothing is pending, and it is deliberately NOT optimistic: a list whose whole
// job is to be trusted should never show a decision the server has not made.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import {
  ApiError,
  acceptSuggestion,
  dismissSuggestion,
  listSuggestions,
  queryKeys,
  type Suggestion,
} from "../lib/api";
import { STATUS_LABELS, SUGGESTION_KIND_LABELS } from "../lib/enums";

export default function SuggestionsPanel({ opportunityId }: { opportunityId?: number }) {
  const queryClient = useQueryClient();
  const { data: suggestions = [], error } = useQuery({
    queryKey: queryKeys.suggestions(opportunityId),
    queryFn: () => listSuggestions(opportunityId),
  });

  function invalidateFor(suggestion: Suggestion) {
    // Prefix match: the pipeline-wide list and every opportunity's.
    void queryClient.invalidateQueries({ queryKey: queryKeys.suggestions() });
    if (suggestion.kind === "status_change") {
      // The status was written, so everything that shows it is stale.
      void queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(suggestion.opportunity_id) });
      void queryClient.invalidateQueries({ queryKey: ["opportunities"] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
    }
  }

  const accept = useMutation({
    mutationFn: (s: Suggestion) => acceptSuggestion(s.id),
    onSuccess: (_d, s) => invalidateFor(s),
  });
  const dismiss = useMutation({
    mutationFn: (s: Suggestion) => dismissSuggestion(s.id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: queryKeys.suggestions() }),
  });

  if (error) {
    return (
      <p className="rounded-md bg-red-50 p-2 text-sm text-red-800">
        Could not load suggestions: {error instanceof ApiError ? error.detail : String(error)}
      </p>
    );
  }
  if (suggestions.length === 0) return null;

  const failure = accept.error ?? dismiss.error;

  return (
    <section className="rounded-lg border border-sky-200 bg-sky-50/50 p-4">
      <div className="mb-1 flex items-baseline justify-between">
        <h2 className="text-sm font-semibold text-sky-900">Suggested by the agent</h2>
        <span className="text-xs text-sky-700">{suggestions.length} to decide</span>
      </div>
      <p className="mb-3 text-xs text-sky-700">
        Nothing changes until you mark one done. Only a status change writes anything.
      </p>
      {failure && (
        <p className="mb-3 rounded border border-red-300 bg-red-50 p-2 text-sm text-red-800">
          {failure instanceof ApiError ? failure.detail : (failure as Error).message}
        </p>
      )}
      <ul className="flex flex-col gap-2">
        {suggestions.map((s) => {
          const busy =
            (accept.isPending && accept.variables?.id === s.id) ||
            (dismiss.isPending && dismiss.variables?.id === s.id);
          return (
            <SuggestionRow
              key={s.id}
              suggestion={s}
              showOpportunity={opportunityId === undefined}
              busy={busy}
              onAccept={() => accept.mutate(s)}
              onDismiss={() => dismiss.mutate(s)}
            />
          );
        })}
      </ul>
    </section>
  );
}

function SuggestionRow({
  suggestion: s,
  showOpportunity,
  busy,
  onAccept,
  onDismiss,
}: {
  suggestion: Suggestion;
  showOpportunity: boolean;
  busy: boolean;
  onAccept: () => void;
  onDismiss: () => void;
}) {
  const toStatus = s.payload.to_status;
  return (
    <li className="rounded-md border border-sky-100 bg-white p-3 text-sm">
      <div className="flex flex-wrap items-baseline gap-2">
        <span className="rounded-full bg-sky-100 px-2 py-0.5 text-[11px] text-sky-800">
          {SUGGESTION_KIND_LABELS[s.kind]}
        </span>
        <span className="font-medium text-slate-900">{s.title}</span>
        {showOpportunity && (
          <Link
            to={`/opportunities/${s.opportunity_id}`}
            className="text-xs text-slate-500 underline underline-offset-2"
          >
            {s.company ?? "(no company)"}
            {s.job_title ? ` — ${s.job_title}` : ""}
          </Link>
        )}
      </div>
      {toStatus && (
        <p className="mt-1 text-xs text-slate-600">
          {STATUS_LABELS[s.opportunity_status]} → <strong>{STATUS_LABELS[toStatus]}</strong>
        </p>
      )}
      <p className="mt-1 text-slate-700">{s.rationale}</p>
      {s.evidence.map((e, i) => (
        <p key={i} className="mt-1 text-xs italic text-slate-500">
          “{e.quote}” — {e.email_id != null ? `email ${e.email_id}` : `note ${e.note_id}`}
        </p>
      ))}
      <div className="mt-2 flex items-center gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onAccept}
          className="rounded bg-sky-800 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-50"
        >
          {toStatus ? `Set to ${STATUS_LABELS[toStatus]}` : "Done"}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onDismiss}
          className="rounded border border-slate-300 px-2.5 py-1 text-xs text-slate-600 disabled:opacity-50"
        >
          Dismiss
        </button>
        {s.agent_run_id && (
          <span className="ml-auto text-[11px] text-slate-400">run {s.agent_run_id}</span>
        )}
      </div>
    </li>
  );
}

// Pipeline home — funnel bar + opportunities grid + "Add Opportunity" (PRD §7A).

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createOpportunity,
  getFunnel,
  listOpportunities,
  queryKeys,
  updateOpportunity,
  type OpportunityCreate,
} from "../lib/api";
import { isTerminal, type Status } from "../lib/enums";
import FunnelBar, { type FunnelSelection } from "../components/FunnelBar";
import OpportunityGrid from "../components/OpportunityGrid";
import AddOpportunityForm from "../components/AddOpportunityForm";

export default function PipelinePage() {
  const queryClient = useQueryClient();
  const [selection, setSelection] = useState<FunnelSelection>(null);
  const [showAddForm, setShowAddForm] = useState(false);
  const [statusChangeError, setStatusChangeError] = useState<string | null>(null);

  const listParams = useMemo(() => {
    if (selection && selection !== "other") return { status: selection as Status };
    if (selection === "other") return { include_terminal: true as const };
    return { include_terminal: false as const };
  }, [selection]);

  const funnelQuery = useQuery({ queryKey: queryKeys.funnel, queryFn: getFunnel });
  const oppsQuery = useQuery({
    queryKey: queryKeys.opportunities(listParams),
    queryFn: () => listOpportunities(listParams),
  });

  const funnel = funnelQuery.data;
  const rawRows = oppsQuery.data;
  const rows = useMemo(() => {
    if (!rawRows) return undefined;
    if (selection === "other") return rawRows.filter((r) => isTerminal(r.status));
    return rawRows;
  }, [rawRows, selection]);

  const invalidatePipelineData = () => {
    queryClient.invalidateQueries({ queryKey: ["opportunities"] });
    queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
  };

  const createMutation = useMutation({
    mutationFn: (body: OpportunityCreate) => createOpportunity(body),
    onSuccess: () => {
      invalidatePipelineData();
      // A new opportunity may have created a new POC — refresh the typeahead.
      queryClient.invalidateQueries({ queryKey: queryKeys.contacts });
      setShowAddForm(false);
    },
  });

  const statusMutation = useMutation({
    mutationFn: ({ id, status }: { id: number; status: Status }) =>
      updateOpportunity(id, { status }),
    onSuccess: (_data, variables) => {
      setStatusChangeError(null);
      invalidatePipelineData();
      queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(variables.id) });
    },
    onError: (error) => {
      setStatusChangeError(
        error instanceof Error ? error.message : "Failed to change status.",
      );
    },
  });

  const pendingStatusId = statusMutation.isPending ? statusMutation.variables?.id : null;

  return (
    <section>
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Pipeline</h1>
        <button
          type="button"
          onClick={() => setShowAddForm(true)}
          className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700"
        >
          + Add opportunity
        </button>
      </div>

      {statusChangeError && (
        <p className="mt-3 rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {statusChangeError}
        </p>
      )}

      <div className="mt-4">
        {funnel ? (
          <FunnelBar funnel={funnel} selected={selection} onSelect={setSelection} />
        ) : funnelQuery.isLoading ? (
          <p className="text-sm text-slate-500">Loading funnel…</p>
        ) : funnelQuery.error ? (
          <p className="text-sm text-red-600">Failed to load funnel.</p>
        ) : null}
      </div>

      {rows ? (
        <OpportunityGrid
          rows={rows}
          onStatusChange={(id, status) => statusMutation.mutate({ id, status })}
          pendingStatusId={pendingStatusId}
        />
      ) : oppsQuery.isLoading ? (
        <p className="mt-6 text-sm text-slate-500">Loading opportunities…</p>
      ) : oppsQuery.error ? (
        <p className="mt-6 text-sm text-red-600">Failed to load opportunities.</p>
      ) : null}

      {showAddForm && (
        <AddOpportunityForm
          onClose={() => {
            setShowAddForm(false);
            createMutation.reset();
          }}
          onSubmit={(body) => createMutation.mutate(body)}
          isSubmitting={createMutation.isPending}
          errorMessage={
createMutation.error ? createMutation.error.message : null
          }
        />
      )}
    </section>
  );
}

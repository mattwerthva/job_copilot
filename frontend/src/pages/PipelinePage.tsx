// Pipeline home — funnel bar + opportunities grid + "Add Opportunity" (PRD §7A).
// OWNER: WP2.1.
//
// WP1.1 (the opportunities/funnel backend) is being built in parallel and
// currently returns 501. We detect that via `ApiError.notImplemented` and
// fall back to mock data shaped by the frozen TS types so this screen is
// fully clickable during development; it wires up live automatically once
// WP1.1 merges (no code change needed here).

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  createOpportunity,
  getFunnel,
  listOpportunities,
  queryKeys,
  updateOpportunity,
  type Funnel,
  type OpportunityCreate,
  type OpportunityListItem,
} from "../lib/api";
import { isTerminal, type Status } from "../lib/enums";
import FunnelBar, { type FunnelSelection } from "../components/FunnelBar";
import OpportunityGrid from "../components/OpportunityGrid";
import AddOpportunityForm from "../components/AddOpportunityForm";

// ── Mock fallback (only used while WP1.1 endpoints 501) ─────────────────────

const MOCK_OPPORTUNITIES: OpportunityListItem[] = [
  {
    id: 1,
    company_id: 1,
    company: { id: 1, name: "Acme Corp", url: null, blurb: null },
    kind: "pipeline",
    job_title: "Staff Engineer",
    jd_url: null,
    jd_text: null,
    jd_blurb: null,
    salary: "$190k base",
    location: "Remote",
    work_mode: "remote",
    excitement: 4,
    status: "interviewing",
    source: "recruiter",
    primary_contact_id: null,
    notes: null,
    created_at: "2026-07-20T10:00:00+00:00",
    updated_at: "2026-08-05T15:30:00+00:00",
    primary_contact: { id: 1, name: "Jamie Lee", title: "Recruiter", email: null, phone: null, company: null, notes: null },
    note_count: 2,
    email_count: 1,
  },
  {
    id: 2,
    // An unknown employer is NULL, not the string "TBD" — the grid label
    // supplies the word (see lib/display.ts).
    company_id: null,
    company: null,
    kind: "pipeline",
    job_title: null,
    jd_url: null,
    jd_text: null,
    jd_blurb: null,
    salary: null,
    location: null,
    work_mode: null,
    excitement: null,
    status: "bookmark",
    source: "inbound",
    primary_contact_id: null,
    notes: null,
    created_at: "2026-08-06T09:00:00+00:00",
    updated_at: "2026-08-06T09:00:00+00:00",
    primary_contact: null,
    note_count: 0,
    email_count: 0,
  },
  {
    id: 3,
    company_id: 2,
    company: { id: 2, name: "Globex", url: null, blurb: null },
    kind: "pipeline",
    job_title: "Eng Manager",
    jd_url: null,
    jd_text: null,
    jd_blurb: null,
    salary: "$210k",
    location: "Hybrid — Austin",
    work_mode: "hybrid",
    excitement: 3,
    status: "screening",
    source: "job_board",
    primary_contact_id: null,
    notes: null,
    created_at: "2026-07-15T10:00:00+00:00",
    updated_at: "2026-08-01T12:00:00+00:00",
    primary_contact: null,
    note_count: 1,
    email_count: 0,
  },
  {
    id: 4,
    company_id: 3,
    company: { id: 3, name: "Initech", url: null, blurb: null },
    kind: "pipeline",
    job_title: "Backend Engineer",
    jd_url: null,
    jd_text: null,
    jd_blurb: null,
    salary: null,
    location: "Onsite",
    work_mode: "onsite",
    excitement: 2,
    status: "on_hold",
    source: "referral",
    primary_contact_id: null,
    notes: null,
    created_at: "2026-06-01T10:00:00+00:00",
    updated_at: "2026-06-20T10:00:00+00:00",
    primary_contact: null,
    note_count: 0,
    email_count: 0,
  },
];

const MOCK_FUNNEL: Funnel = {
  pipeline: [
    { status: "bookmark", count: 1 },
    { status: "applied", count: 0 },
    { status: "screening", count: 1 },
    { status: "interviewing", count: 1 },
    { status: "no_response", count: 0 },
  ],
  other: [
    { status: "negotiating", count: 0 },
    { status: "on_hold", count: 1 },
    { status: "not_interested", count: 0 },
    { status: "recruiter_looking", count: 0 },
    { status: "not_selected", count: 0 },
    { status: "archived", count: 0 },
  ],
  pipeline_total: 3,
  other_total: 1,
  total: 4,
};

function isNotImplemented(error: unknown): boolean {
  return error instanceof ApiError && error.notImplemented;
}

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

  const usingMockFunnel = isNotImplemented(funnelQuery.error);
  const usingMockOpps = isNotImplemented(oppsQuery.error);
  const backendNotReady = usingMockFunnel || usingMockOpps;

  const funnel = funnelQuery.data ?? (usingMockFunnel ? MOCK_FUNNEL : undefined);

  const rawRows = oppsQuery.data ?? (usingMockOpps ? MOCK_OPPORTUNITIES : undefined);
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
        isNotImplemented(error)
          ? "Status changes will work once the backend (WP1.1) lands — not implemented yet."
          : error instanceof Error
            ? error.message
            : "Failed to change status.",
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

      {backendNotReady && (
        <p className="mt-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Backend not implemented yet (WP1.1) — showing sample data. This screen wires up
          automatically once the API lands.
        </p>
      )}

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
            createMutation.error
              ? isNotImplemented(createMutation.error)
                ? "Creating will work once the backend (WP1.1) lands — not implemented yet."
                : createMutation.error.message
              : null
          }
        />
      )}
    </section>
  );
}

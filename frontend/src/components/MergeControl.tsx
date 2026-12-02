// Merge another opportunity into this one (requirements/018_opportunity_merge.md §3).
//
// Armed like ConfirmButton, but the arming step is a request: the first click
// runs the merge as a dry run (the backend rolls it back) and shows what would
// move; the second click merges. The confirm button merges the id the PREVIEW
// returned, not whatever is in the input now, and editing the input disarms it
// — so what you read is what you merge.
//
// Both steps are `useMutation`, the preview included even though it writes
// nothing: it is the result of a click, not cached server state. As a query it
// would refetch on window focus and could change under the confirm button.
//
// An id rather than a picker: by the time you merge you have found the
// duplicate, and an id cannot be mis-clicked in a long list.

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  mergeOpportunity,
  queryKeys,
  type MergeCounts,
  type Opportunity,
  type OpportunityMergeResult,
} from "../lib/api";
import { UNKNOWN_COMPANY_LABEL } from "../lib/display";

interface MergeControlProps {
  keeperId: number;
}

export default function MergeControl({ keeperId }: MergeControlProps) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState("");
  const [done, setDone] = useState<OpportunityMergeResult | null>(null);

  const preview = useMutation({
    mutationFn: (duplicateId: number) =>
      mergeOpportunity(keeperId, { duplicate_id: duplicateId, dry_run: true }),
  });

  const merge = useMutation({
    mutationFn: (duplicateId: number) => mergeOpportunity(keeperId, { duplicate_id: duplicateId }),
    onSuccess: (result) => {
      setDone(result);
      close();
      // Everything on this page can have changed — fields, timeline, contacts,
      // proposals, suggestions, briefs — and the grid and funnel lost a row.
      for (const key of [
        queryKeys.opportunity(keeperId),
        ["opportunities"],
        queryKeys.funnel,
        queryKeys.contacts,
        queryKeys.proposals(keeperId),
        queryKeys.suggestions(),
        queryKeys.briefs(keeperId),
      ]) {
        queryClient.invalidateQueries({ queryKey: key });
      }
      queryClient.removeQueries({ queryKey: queryKeys.opportunity(result.duplicate.id) });
    },
  });

  function close() {
    setOpen(false);
    setInput("");
    preview.reset();
  }

  const duplicateId = /^\s*#?\d+\s*$/.test(input) ? Number(input.replace("#", "")) : null;
  const armed = preview.data;

  if (!open) {
    return (
      <span className="flex items-center gap-2">
        {done && (
          <span className="text-xs text-emerald-700">
            Merged #{done.duplicate.id}: {movedSummary(done.moved)}
          </span>
        )}
        <button
          type="button"
          title="Fold a duplicate opportunity into this one"
          onClick={() => {
            setDone(null);
            setOpen(true);
          }}
          className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-600 hover:bg-slate-100"
        >
          Merge…
        </button>
      </span>
    );
  }

  return (
    <span className="flex flex-wrap items-center justify-end gap-2 text-xs">
      <label className="flex items-center gap-1 text-slate-600">
        Merge #
        <input
          autoFocus
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            preview.reset(); // a different id disarms
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && duplicateId !== null && !armed) preview.mutate(duplicateId);
            if (e.key === "Escape") close();
          }}
          inputMode="numeric"
          className="w-16 rounded border border-slate-300 px-1 py-0.5"
        />
        into this one
      </label>

      {armed ? (
        <>
          <span className="text-slate-700">{previewSummary(armed)}</span>
          <button
            type="button"
            disabled={merge.isPending}
            onClick={() => merge.mutate(armed.duplicate.id)}
            className="rounded-md bg-red-600 px-2 py-1 font-medium text-white hover:bg-red-700 disabled:opacity-50"
          >
            {merge.isPending ? "Merging…" : `Merge #${armed.duplicate.id} — cannot be undone`}
          </button>
        </>
      ) : (
        <button
          type="button"
          disabled={duplicateId === null || preview.isPending}
          onClick={() => duplicateId !== null && preview.mutate(duplicateId)}
          className="rounded-md border border-slate-300 px-2 py-1 text-slate-600 hover:bg-slate-100 disabled:opacity-40"
        >
          {preview.isPending ? "Checking…" : "Preview"}
        </button>
      )}

      <button type="button" onClick={close} className="px-1 text-slate-500 hover:text-slate-700">
        Cancel
      </button>

      {(preview.error || merge.error) && (
        <span className="basis-full text-right text-red-600">
          {errorText(preview.error ?? merge.error)}
        </span>
      )}
    </span>
  );
}

function label(o: Opportunity): string {
  const company = o.company?.name?.trim() || UNKNOWN_COMPANY_LABEL;
  return `${company} — ${o.job_title?.trim() || "untitled"} (${o.status})`;
}

/** Chunks are left out: they follow their notes and mean nothing on their own. */
function movedSummary(m: MergeCounts): string {
  const parts = (
    [
      [m.notes, "note"],
      [m.emails, "email"],
      [m.contacts, "new contact"],
      [m.status_changes, "status change"],
      [m.field_proposals, "proposal"],
      [m.agent_suggestions, "suggestion"],
      [m.briefs, "brief"],
    ] as const
  )
    .filter(([n]) => n > 0)
    .map(([n, noun]) => `${n} ${noun}${n === 1 ? "" : "s"}`);
  return parts.length ? parts.join(", ") : "nothing attached";
}

function previewSummary(r: OpportunityMergeResult): string {
  const lines = [`#${r.duplicate.id} ${label(r.duplicate)}: moves ${movedSummary(r.moved)}`];
  if (r.filled_fields.length) lines.push(`fills ${r.filled_fields.join(", ")}`);
  if (r.suggestions_dismissed) lines.push(`dismisses ${r.suggestions_dismissed} repeated suggestion(s)`);
  return lines.join("; ") + ".";
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  return error instanceof Error ? error.message : "Something went wrong.";
}

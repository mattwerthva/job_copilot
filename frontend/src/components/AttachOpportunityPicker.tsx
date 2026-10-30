// Small reusable control: pick an existing opportunity and attach.
// Owned by WP2.3 (Sync screen); shared by the Mail page and the timeline (I3c).
//
// Alphabetical by label, active roles first and the parked or closed ones in
// their own group. The list it is given decides what can be picked: callers
// pass closed opportunities too, because mail and notes keep arriving about a
// role after it ends ("not selected" is when the feedback email comes).

import { useState } from "react";
import type { OpportunityListItem } from "../lib/api";
import { opportunitySlug } from "../lib/display";
import { isTerminal } from "../lib/enums";

function byLabel(a: OpportunityListItem, b: OpportunityListItem): number {
  return opportunitySlug(a).localeCompare(opportunitySlug(b), undefined, { sensitivity: "base" });
}

function Options({ items }: { items: OpportunityListItem[] }) {
  return items.map((opp) => (
    <option key={opp.id} value={opp.id}>
      {opportunitySlug(opp)}
      {opp.job_title ? ` · ${opp.job_title}` : ""}
    </option>
  ));
}

interface AttachOpportunityPickerProps {
  opportunities: OpportunityListItem[];
  disabled?: boolean;
  pending?: boolean;
  onAttach: (opportunityId: number) => void;
}

export default function AttachOpportunityPicker({
  opportunities,
  disabled,
  pending,
  onAttach,
}: AttachOpportunityPickerProps) {
  const [selected, setSelected] = useState<string>("");
  const sorted = [...opportunities].sort(byLabel);
  const active = sorted.filter((o) => !isTerminal(o.status));
  const parked = sorted.filter((o) => isTerminal(o.status));

  return (
    <form
      className="flex items-center gap-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        if (selected) onAttach(Number(selected));
      }}
    >
      <select
        className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 disabled:opacity-50"
        value={selected}
        disabled={disabled || opportunities.length === 0}
        onChange={(e) => setSelected(e.target.value)}
      >
        <option value="">
          {opportunities.length === 0 ? "No opportunities yet" : "Attach to..."}
        </option>
        {parked.length > 0 ? (
          <>
            <optgroup label="Active">
              <Options items={active} />
            </optgroup>
            <optgroup label="Parked or closed">
              <Options items={parked} />
            </optgroup>
          </>
        ) : (
          <Options items={active} />
        )}
      </select>
      <button
        type="submit"
        disabled={disabled || !selected}
        className="rounded-md bg-slate-900 px-2 py-1 text-xs font-medium text-white disabled:cursor-not-allowed disabled:bg-slate-300"
      >
        {pending ? "Attaching..." : "Attach"}
      </button>
    </form>
  );
}

// Small reusable control: pick an existing opportunity and attach.
// Owned by WP2.3 (Sync screen) — do not edit outside that WP.

import { useState } from "react";
import type { OpportunityListItem } from "../lib/api";
import { opportunitySlug } from "../lib/display";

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
        {opportunities.map((opp) => (
          <option key={opp.id} value={opp.id}>
            {opportunitySlug(opp)}
          </option>
        ))}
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

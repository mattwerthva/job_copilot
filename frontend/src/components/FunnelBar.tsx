// Funnel bar — per-status counts across the top of the Pipeline screen (PRD §7A).
// OWNER: WP2.1. Small, self-contained — do not extend for other screens.

import type { Funnel } from "../lib/api";
import { PIPELINE_STATUSES, STATUS_LABELS, type Status } from "../lib/enums";

export type FunnelSelection = Status | "other" | null;

interface FunnelBarProps {
  funnel: Funnel;
  selected: FunnelSelection;
  onSelect: (selection: FunnelSelection) => void;
}

function Segment({
  label,
  count,
  isSelected,
  onClick,
}: {
  label: string;
  count: number;
  isSelected: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex-1 min-w-[7rem] rounded-lg border px-3 py-2 text-left transition-colors ${
        isSelected
          ? "border-slate-900 bg-slate-900 text-white"
          : "border-slate-200 bg-white hover:border-slate-400"
      }`}
    >
      <div className="text-2xl font-semibold">{count}</div>
      <div className={`text-xs ${isSelected ? "text-slate-200" : "text-slate-500"}`}>{label}</div>
    </button>
  );
}

/** Pipeline statuses in order, plus one collapsed "other" bucket for terminal/parked. */
export default function FunnelBar({ funnel, selected, onSelect }: FunnelBarProps) {
  const countFor = (status: Status) =>
    funnel.pipeline.find((b) => b.status === status)?.count ?? 0;

  const toggle = (value: FunnelSelection) => onSelect(selected === value ? null : value);

  return (
    <div className="flex flex-wrap gap-2">
      {PIPELINE_STATUSES.map((status) => (
        <Segment
          key={status}
          label={STATUS_LABELS[status]}
          count={countFor(status)}
          isSelected={selected === status}
          onClick={() => toggle(status)}
        />
      ))}
      <Segment
        label="Other"
        count={funnel.other_total}
        isSelected={selected === "other"}
        onClick={() => toggle("other")}
      />
    </div>
  );
}

// Opportunities grid — the Pipeline home table (PRD §7A).
// OWNER: WP2.1. Small, self-contained — do not extend for other screens.

import { Link } from "react-router-dom";
import type { OpportunityListItem } from "../lib/api";
import { STATUS_LABELS, STATUSES, type Status } from "../lib/enums";

interface OpportunityGridProps {
  rows: OpportunityListItem[];
  onStatusChange: (id: number, status: Status) => void;
  pendingStatusId?: number | null;
}

function formatUpdated(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export default function OpportunityGrid({
  rows,
  onStatusChange,
  pendingStatusId,
}: OpportunityGridProps) {
  if (rows.length === 0) {
    return <p className="mt-6 text-sm text-slate-500">No opportunities match this view.</p>;
  }

  return (
    <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-3 py-2">Company</th>
            <th className="px-3 py-2">Job title</th>
            <th className="px-3 py-2">Status</th>
            <th className="px-3 py-2">Salary</th>
            <th className="px-3 py-2">Excitement</th>
            <th className="px-3 py-2">Primary contact</th>
            <th className="px-3 py-2">Updated</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((row) => (
            <tr key={row.id} className="hover:bg-slate-50">
              <td className="px-3 py-2 font-medium">
                <Link to={`/opportunities/${row.id}`} className="text-slate-900 hover:underline">
                  {row.company}
                </Link>
              </td>
              <td className="px-3 py-2 text-slate-700">{row.job_title ?? "—"}</td>
              <td className="px-3 py-2">
                <select
                  value={row.status}
                  disabled={pendingStatusId === row.id}
                  onChange={(e) => onStatusChange(row.id, e.target.value as Status)}
                  className="rounded border border-slate-300 bg-white px-1.5 py-1 text-xs disabled:opacity-50"
                >
                  {STATUSES.map((s) => (
                    <option key={s} value={s}>
                      {STATUS_LABELS[s]}
                    </option>
                  ))}
                </select>
              </td>
              <td className="px-3 py-2 text-slate-700">{row.salary ?? "—"}</td>
              <td className="px-3 py-2 text-slate-700">
                {row.excitement != null ? "★".repeat(row.excitement) : "—"}
              </td>
              <td className="px-3 py-2 text-slate-700">{row.primary_contact?.name ?? "—"}</td>
              <td className="px-3 py-2 text-slate-500">{formatUpdated(row.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

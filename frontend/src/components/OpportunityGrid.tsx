// Opportunities grid — the Pipeline home table (PRD §7A).
// OWNER: WP2.1. Small, self-contained — do not extend for other screens.
//
// Sorting is CLIENT-SIDE on purpose. `GET /opportunities` returns the whole
// filtered set (no LIMIT/OFFSET), so the browser holds every matching row and
// sorting here is exactly as correct as an ORDER BY would be — at the cost of
// no new query params, no contract change. If the list ever grows a page
// boundary, sorting must move into the service layer in the same change:
// sorting one page and calling it a sorted table is the bug this comment exists
// to prevent.

import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { OpportunityListItem } from "../lib/api";
import { opportunitySlug } from "../lib/display";
import { STATUS_LABELS, STATUSES, type Status } from "../lib/enums";

interface OpportunityGridProps {
  rows: OpportunityListItem[];
  onStatusChange: (id: number, status: Status) => void;
  pendingStatusId?: number | null;
}

// ── Sorting ─────────────────────────────────────────────────────────────────

type SortKey = "opportunity" | "job_title" | "status" | "salary" | "excitement" | "updated_at";
type SortDir = "asc" | "desc";

interface Sort {
  key: SortKey;
  dir: SortDir;
}

const DEFAULT_SORT: Sort = { key: "opportunity", dir: "asc" };

/** Which way a column sorts on its FIRST click. Text reads best A→Z; money,
 *  stars and dates are asked about "biggest/newest first", so one click should
 *  land there rather than showing the least interesting rows. */
const INITIAL_DIR: Record<SortKey, SortDir> = {
  opportunity: "asc",
  job_title: "asc",
  status: "asc",
  salary: "desc",
  excitement: "desc",
  updated_at: "desc",
};

/** `salary` is free text ("$190k base", "$210k", "190,000"), so a lexical sort
 *  ranks $95k above $190k. Pull the first number out and apply a k/m
 *  multiplier; anything with no number at all falls through to a text compare,
 *  which is the honest answer for a value like "DOE". */
function salaryValue(salary: string | null): number | null {
  if (!salary) return null;
  const match = salary.replace(/,/g, "").match(/(\d+(?:\.\d+)?)\s*([kKmM])?/);
  if (!match) return null;
  const amount = Number.parseFloat(match[1]);
  const suffix = match[2]?.toLowerCase();
  if (suffix === "k") return amount * 1_000;
  if (suffix === "m") return amount * 1_000_000;
  return amount;
}

/** The value a column sorts on. `null` means "blank" and always sorts last. */
function sortValue(row: OpportunityListItem, key: SortKey): string | number | null {
  switch (key) {
    case "opportunity":
      return opportunitySlug(row);
    case "job_title":
      return row.job_title?.trim() || null;
    case "status":
      // Funnel order, not alphabetical: STATUSES is ordered bookmark →
      // negotiating → terminal and that order carries meaning. Sorting the
      // labels would file "Applied" before "Applying".
      return STATUSES.indexOf(row.status);
    case "salary":
      return salaryValue(row.salary) ?? row.salary?.trim() ?? null;
    case "excitement":
      return row.excitement;
    case "updated_at": {
      const t = new Date(row.updated_at).getTime();
      return Number.isNaN(t) ? null : t;
    }
  }
}

function compare(a: string | number | null, b: string | number | null, dir: SortDir): number {
  // Blanks sink to the bottom in BOTH directions — a column of "—" at the top
  // of a descending sort is noise, never what was asked for.
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;

  const cmp =
    typeof a === "number" && typeof b === "number"
      ? a - b
      : String(a).localeCompare(String(b), undefined, { sensitivity: "base", numeric: true });
  return dir === "asc" ? cmp : -cmp;
}

function sortRows(rows: OpportunityListItem[], sort: Sort): OpportunityListItem[] {
  return [...rows].sort((a, b) => {
    const cmp = compare(sortValue(a, sort.key), sortValue(b, sort.key), sort.dir);
    // Ties break on id so the order is fully determined — two rows that look
    // identical don't shuffle when the list refetches.
    return cmp !== 0 ? cmp : a.id - b.id;
  });
}

interface SortHeaderProps {
  label: string;
  sortKey: SortKey;
  sort: Sort;
  onSort: (key: SortKey) => void;
}

function SortHeader({ label, sortKey, sort, onSort }: SortHeaderProps) {
  const active = sort.key === sortKey;
  return (
    <th
      className="px-3 py-2"
      // `aria-sort` is what tells a screen reader this table is sorted and
      // which way — the arrow glyph alone says nothing to one.
      aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
    >
      <button
        type="button"
        onClick={() => onSort(sortKey)}
        className="group flex items-center gap-1 uppercase tracking-wide hover:text-slate-900"
      >
        {label}
        <span className={active ? "text-slate-900" : "text-slate-300 group-hover:text-slate-400"}>
          {active ? (sort.dir === "asc" ? "▲" : "▼") : "▲"}
        </span>
      </button>
    </th>
  );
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
  const [sort, setSort] = useState<Sort>(DEFAULT_SORT);
  const sorted = useMemo(() => sortRows(rows, sort), [rows, sort]);

  // Clicking the active column flips it; clicking a new one starts in whichever
  // direction that column is actually useful in.
  const handleSort = (key: SortKey) =>
    setSort((prev) =>
      prev.key === key
        ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
        : { key, dir: INITIAL_DIR[key] },
    );

  if (rows.length === 0) {
    return <p className="mt-6 text-sm text-slate-500">No opportunities match this view.</p>;
  }

  const headerProps = { sort, onSort: handleSort };

  return (
    <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
          <tr>
            <SortHeader label="Opportunity" sortKey="opportunity" {...headerProps} />
            <SortHeader label="Job title" sortKey="job_title" {...headerProps} />
            <SortHeader label="Status" sortKey="status" {...headerProps} />
            <SortHeader label="Salary" sortKey="salary" {...headerProps} />
            <SortHeader label="Excitement" sortKey="excitement" {...headerProps} />
            <SortHeader label="Updated" sortKey="updated_at" {...headerProps} />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {sorted.map((row) => (
            <tr key={row.id} className="hover:bg-slate-50">
              <td className="px-3 py-2 font-medium">
                <Link to={`/opportunities/${row.id}`} className="text-slate-900 hover:underline">
                  {opportunitySlug(row)}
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
              <td className="px-3 py-2 text-slate-500">{formatUpdated(row.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

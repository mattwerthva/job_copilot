// Company combobox — pick an existing employer (filter-as-you-type), add a new
// one, clear it, or rename the one you're on.
//
// Deliberately the same shape as PocCombobox: a plain input plus a filtered
// list, no combobox library. The backend resolves a NAME to a company row
// (case-insensitive reuse, else create), so all this component emits is a
// string — which keeps the client from having to know company ids at all.
//
// The one idea it adds is that two different intents look identical when you're
// typing. Editing "Globex" to "Globex Holdings" could mean:
//
//   REPOINT — this role is actually at a different employer  → PATCH the opportunity
//   RENAME  — the employer changed its name                  → PATCH the company
//
// No amount of string comparison can tell those apart, so the component asks
// instead of guessing, and shows the role count on the rename so the blast
// radius is visible BEFORE the click rather than discovered after it.

import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { listCompanies, queryKeys, type Company, type CompanyListItem } from "../lib/api";
import { UNKNOWN_COMPANY_LABEL } from "../lib/display";

interface CompanyComboboxProps {
  value: string;
  onChange: (name: string) => void;
  /** The employer currently stored on this row, when there is one. Supplying it
   * enables the rename option; omit it (Add-Opportunity) and only repoint/create
   * are offered, because there is nothing yet to rename. */
  current?: Company | null;
  onRename?: (companyId: number, name: string) => void;
  placeholder?: string;
  autoFocus?: boolean;
  id?: string;
}

export default function CompanyCombobox({
  value,
  onChange,
  current,
  onRename,
  placeholder,
  autoFocus,
  id,
}: CompanyComboboxProps) {
  const [open, setOpen] = useState(false);
  const blurTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // `staleTime` keeps this from refetching on every focus. A company created
  // through this very field appears once the list is invalidated by the mutation
  // that created it — same contract PocCombobox relies on.
  const { data: companies = [] } = useQuery({
    queryKey: queryKeys.companies,
    queryFn: listCompanies,
    staleTime: 30_000,
  });

  const query = value.trim().toLowerCase();

  const matches = useMemo(() => {
    if (!query) return companies.slice(0, 8);
    return companies.filter((c) => c.name.toLowerCase().includes(query)).slice(0, 8);
  }, [companies, query]);

  const exactExists = companies.some((c) => c.name.toLowerCase() === query);
  const isRenameOfCurrent =
    current != null && onRename != null && query.length > 0 && !exactExists;
  const showAddNew = query.length > 0 && !exactExists;

  function choose(name: string) {
    onChange(name);
    setOpen(false);
  }

  return (
    <div className="relative">
      <input
        id={id}
        autoFocus={autoFocus}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => {
          blurTimer.current = setTimeout(() => setOpen(false), 120);
        }}
        placeholder={placeholder ?? `Start typing an employer… (blank = ${UNKNOWN_COMPANY_LABEL})`}
        className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        autoComplete="off"
        role="combobox"
        aria-expanded={open}
        aria-controls="company-combobox-list"
      />

      {open && (matches.length > 0 || showAddNew) && (
        <ul
          id="company-combobox-list"
          role="listbox"
          className="absolute z-10 mt-1 max-h-56 w-full overflow-auto rounded border border-slate-200 bg-white py-1 shadow-lg"
          onMouseDown={(e) => e.preventDefault()}
        >
          {matches.map((c: CompanyListItem) => (
            <li key={c.id}>
              <button
                type="button"
                onClick={() => choose(c.name)}
                className="flex w-full flex-col items-start px-2 py-1.5 text-left text-sm hover:bg-slate-100"
              >
                <span className="font-medium">{c.name}</span>
                <span className="text-xs text-slate-500">
                  {c.opportunity_count === 1 ? "1 role" : `${c.opportunity_count} roles`}
                  {c.url ? " · has website" : ""}
                </span>
              </button>
            </li>
          ))}

          {showAddNew && (
            <li>
              <button
                type="button"
                onClick={() => choose(value.trim())}
                className="w-full px-2 py-1.5 text-left text-sm text-emerald-700 hover:bg-emerald-50"
              >
                + Move this role to a new employer “{value.trim()}”
              </button>
            </li>
          )}

          {isRenameOfCurrent && (
            <li className="border-t border-slate-100">
              <button
                type="button"
                onClick={() => {
                  onRename!(current!.id, value.trim());
                  setOpen(false);
                }}
                className="w-full px-2 py-1.5 text-left text-sm text-amber-700 hover:bg-amber-50"
              >
                ✎ Rename “{current!.name}” to “{value.trim()}”
                <span className="block text-xs text-amber-600">
                  changes every role at this employer
                </span>
              </button>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

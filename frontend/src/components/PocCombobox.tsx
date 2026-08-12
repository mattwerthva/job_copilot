// POC combobox — pick an existing person (filter-as-you-type) or add a new one.
//
// Reusable across every "who is the POC?" surface (Add Opportunity now; the
// future Note→opportunity flow later). It is deliberately name-only: the backend
// resolves a name to a contact (case-insensitive reuse, else create), so all this
// component has to emit is the chosen name string.
//
// Built without a combobox library on purpose — a plain input + a filtered list
// is enough here, and keeps the mechanism visible.

import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { listContacts, queryKeys, type Contact } from "../lib/api";

interface PocComboboxProps {
  value: string;
  onChange: (name: string) => void;
  placeholder?: string;
  autoFocus?: boolean;
  id?: string;
}

export default function PocCombobox({
  value,
  onChange,
  placeholder,
  autoFocus,
  id,
}: PocComboboxProps) {
  const [open, setOpen] = useState(false);
  const blurTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // The address book. `staleTime` keeps it from refetching on every focus; a
  // freshly-created POC shows up next time the list is invalidated.
  const { data: contacts = [] } = useQuery({
    queryKey: queryKeys.contacts,
    queryFn: listContacts,
    staleTime: 30_000,
  });

  const query = value.trim().toLowerCase();

  const matches = useMemo(() => {
    if (!query) return contacts.slice(0, 8);
    return contacts.filter((c) => c.name.toLowerCase().includes(query)).slice(0, 8);
  }, [contacts, query]);

  // Offer "add new" only when what's typed isn't already an exact existing name.
  const exactExists = contacts.some((c) => c.name.toLowerCase() === query);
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
          // Delay so a click on an option registers before we close.
          blurTimer.current = setTimeout(() => setOpen(false), 120);
        }}
        placeholder={placeholder ?? "Start typing a name…"}
        className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        autoComplete="off"
        role="combobox"
        aria-expanded={open}
        aria-controls="poc-combobox-list"
      />

      {open && (matches.length > 0 || showAddNew) && (
        <ul
          id="poc-combobox-list"
          role="listbox"
          className="absolute z-10 mt-1 max-h-56 w-full overflow-auto rounded border border-slate-200 bg-white py-1 shadow-lg"
          // Keep focus on the input (prevents the blur-close race on click).
          onMouseDown={(e) => e.preventDefault()}
        >
          {matches.map((c: Contact) => (
            <li key={c.id}>
              <button
                type="button"
                onClick={() => choose(c.name)}
                className="flex w-full flex-col items-start px-2 py-1.5 text-left text-sm hover:bg-slate-100"
              >
                <span className="font-medium">{c.name}</span>
                {(c.title || c.company) && (
                  <span className="text-xs text-slate-500">
                    {[c.title, c.company].filter(Boolean).join(" · ")}
                  </span>
                )}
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
                + Add new POC “{value.trim()}”
              </button>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

// Generic inline-edit field used across the Opportunity detail screen
// (WP2.2): click-to-edit text/textarea, or an always-live select. Keeps the
// header/JD panel free of repeated edit-state plumbing.
//
// OWNER: WP2.2 — do not edit from other screens.

import { useState } from "react";

export interface DetailInlineFieldOption {
  value: string;
  label: string;
}

export interface DetailInlineFieldProps {
  label: string;
  value: string | null;
  /** Called with the new value; `null` means "clear the field". */
  onSave: (value: string | null) => void;
  type?: "text" | "url" | "textarea" | "select";
  options?: DetailInlineFieldOption[];
  placeholder?: string;
  rows?: number;
  /** If false, an empty save is ignored (reverts) instead of clearing to null. */
  allowClear?: boolean;
}

export default function DetailInlineField({
  label,
  value,
  onSave,
  type = "text",
  options,
  placeholder,
  rows = 3,
  allowClear = true,
}: DetailInlineFieldProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value ?? "");

  function startEdit() {
    setDraft(value ?? "");
    setEditing(true);
  }

  function commit(next: string) {
    const trimmed = next.trim();
    if (trimmed === "" && !allowClear) {
      setEditing(false);
      return;
    }
    onSave(trimmed === "" ? null : trimmed);
    setEditing(false);
  }

  function cancel() {
    setEditing(false);
  }

  if (type === "select") {
    return (
      <label className="flex flex-col gap-1 text-sm">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</span>
        <select
          className="rounded border border-slate-300 bg-white px-2 py-1"
          value={value ?? ""}
          onChange={(e) => {
            const next = e.target.value;
            if (next === "" && !allowClear) return;
            onSave(next === "" ? null : next);
          }}
        >
          {allowClear && <option value="">—</option>}
          {options?.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
    );
  }

  if (!editing) {
    return (
      <div className="flex flex-col gap-1 text-sm">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</span>
        <button
          type="button"
          onClick={startEdit}
          className="rounded px-2 py-1 text-left hover:bg-slate-100"
        >
          {type === "url" && value ? (
            <a
              href={value}
              target="_blank"
              rel="noreferrer"
              className="text-blue-600 underline"
              onClick={(e) => e.stopPropagation()}
            >
              {value}
            </a>
          ) : (
            <span className={`whitespace-pre-wrap ${value ? "" : "text-slate-400"}`}>
              {value || placeholder || "—"}
            </span>
          )}
        </button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1 text-sm">
      <span className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</span>
      {type === "textarea" ? (
        <textarea
          autoFocus
          rows={rows}
          className="rounded border border-slate-300 px-2 py-1"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") cancel();
          }}
        />
      ) : (
        <input
          autoFocus
          type="text"
          className="rounded border border-slate-300 px-2 py-1"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") commit(draft);
            if (e.key === "Escape") cancel();
          }}
        />
      )}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => commit(draft)}
          className="rounded bg-slate-900 px-2 py-1 text-xs text-white"
        >
          Save
        </button>
        <button type="button" onClick={cancel} className="rounded px-2 py-1 text-xs text-slate-600">
          Cancel
        </button>
      </div>
    </div>
  );
}

// Add Opportunity — minimal create form (PRD §2.4 "create-with-nothing").
// OWNER: WP2.1. Small, self-contained — do not extend for other screens.
//
// The POC is the only required field. Company used to be, but an unknown
// employer is now the absence of a company rather than the string "TBD"
// (migration 0005) — and when a recruiter first pings, the person IS the
// identifying fact. Leaving company blank is a legitimate, common state: the
// row reads "TBD - {POC}" until the client is named.

import { useState } from "react";
import type { OpportunityCreate } from "../lib/api";
import CompanyCombobox from "./CompanyCombobox";
import { UNKNOWN_COMPANY_LABEL } from "../lib/display";
import { OPPORTUNITY_SOURCES, OPPORTUNITY_SOURCE_LABELS, WORK_MODES, WORK_MODE_LABELS } from "../lib/enums";
import PocCombobox from "./PocCombobox";

interface AddOpportunityFormProps {
  onSubmit: (body: OpportunityCreate) => void;
  onClose: () => void;
  isSubmitting?: boolean;
  errorMessage?: string | null;
}

export default function AddOpportunityForm({
  onSubmit,
  onClose,
  isSubmitting,
  errorMessage,
}: AddOpportunityFormProps) {
  const [company, setCompany] = useState("");
  const [pocName, setPocName] = useState("");
  const [jobTitle, setJobTitle] = useState("");
  const [salary, setSalary] = useState("");
  const [workMode, setWorkMode] = useState("");
  const [excitement, setExcitement] = useState("");
  const [source, setSource] = useState("");
  const [notes, setNotes] = useState("");

  // A POC is required (PRD Amendment A): every opportunity gets a primary POC,
  // and it is what keeps a company-less row legible in the grid. The backend
  // reuses an existing contact by name or creates one.
  const canSubmit = pocName.trim().length > 0 && !isSubmitting;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSubmit) return;
    onSubmit({
      // Blank (or "TBD") resolves to no company at all — the backend will not
      // mint a placeholder employer.
      company_name: company.trim() || undefined,
      poc_name: pocName.trim(),
      job_title: jobTitle.trim() || undefined,
      salary: salary.trim() || undefined,
      work_mode: workMode ? (workMode as OpportunityCreate["work_mode"]) : undefined,
      excitement: excitement ? Number(excitement) : undefined,
      source: source ? (source as OpportunityCreate["source"]) : undefined,
      notes: notes.trim() || undefined,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 px-4 py-10">
      <div className="w-full max-w-md rounded-lg bg-white p-5 shadow-xl">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Add opportunity</h2>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-700"
            aria-label="Close"
          >
            ✕
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          <div>
            <label htmlFor="company-name" className="block text-xs font-medium text-slate-600">
              Company
            </label>
            <CompanyCombobox
              id="company-name"
              autoFocus
              value={company}
              onChange={setCompany}
            />
            <p className="mt-1 text-xs text-slate-400">
              Pick an existing employer or type a new one. Leave blank if the recruiter
              hasn’t named the client — it shows as “{UNKNOWN_COMPANY_LABEL}”.
            </p>
          </div>

          <div>
            <label htmlFor="poc-name" className="block text-xs font-medium text-slate-600">
              POC <span className="text-red-500">*</span>
            </label>
            <PocCombobox
              id="poc-name"
              value={pocName}
              onChange={setPocName}
              placeholder="Recruiter or contact name"
            />
            <p className="mt-1 text-xs text-slate-400">
              Pick an existing contact or type a new name.
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600">Job title</label>
            <input
              value={jobTitle}
              onChange={(e) => setJobTitle(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600">Salary</label>
            <input
              value={salary}
              onChange={(e) => setSalary(e.target.value)}
              placeholder="$180k base"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-600">Work mode</label>
              <select
                value={workMode}
                onChange={(e) => setWorkMode(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
              >
                <option value="">—</option>
                {WORK_MODES.map((m) => (
                  <option key={m} value={m}>
                    {WORK_MODE_LABELS[m]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600">Excitement</label>
              <select
                value={excitement}
                onChange={(e) => setExcitement(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
              >
                <option value="">—</option>
                {[1, 2, 3, 4, 5].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600">Source</label>
              <select
                value={source}
                onChange={(e) => setSource(e.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
              >
                <option value="">—</option>
                {OPPORTUNITY_SOURCES.map((s) => (
                  <option key={s} value={s}>
                    {OPPORTUNITY_SOURCE_LABELS[s]}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600">Notes</label>
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={2}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
          </div>

          {errorMessage && <p className="text-sm text-red-600">{errorMessage}</p>}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-100"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!canSubmit}
              className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-40"
            >
              {isSubmitting ? "Adding…" : "Add opportunity"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

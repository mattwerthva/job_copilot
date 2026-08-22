// Opportunity detail header — company, title, status, salary, excitement,
// links, plus a few extra facts (location/work mode/lead source/notes).
// Every field is inline-editable via DetailInlineField; edits PATCH only the
// changed field (PRD §7B).
//
// OWNER: WP2.2 — do not edit from other screens.

import { useState } from "react";
import type { Company, CompanyUpdate, Opportunity, OpportunityUpdate } from "../lib/api";
import type { Status, WorkMode, OpportunitySource, OpportunityKind } from "../lib/enums";
import {
  PIPELINE_STATUSES,
  TERMINAL_STATUSES,
  STATUS_LABELS,
  WORK_MODES,
  WORK_MODE_LABELS,
  OPPORTUNITY_SOURCES,
  OPPORTUNITY_SOURCE_LABELS,
  OPPORTUNITY_KINDS,
  OPPORTUNITY_KIND_LABELS,
} from "../lib/enums";
import DetailInlineField from "./DetailInlineField";
import CompanyCombobox from "./CompanyCombobox";
import { UNKNOWN_COMPANY_LABEL } from "../lib/display";

const STATUS_OPTIONS = [...PIPELINE_STATUSES, ...TERMINAL_STATUSES].map((s) => ({
  value: s,
  label: STATUS_LABELS[s],
}));
const WORK_MODE_OPTIONS = WORK_MODES.map((w) => ({ value: w, label: WORK_MODE_LABELS[w] }));
const SOURCE_OPTIONS = OPPORTUNITY_SOURCES.map((s) => ({
  value: s,
  label: OPPORTUNITY_SOURCE_LABELS[s],
}));
const EXCITEMENT_OPTIONS = [1, 2, 3, 4, 5].map((n) => ({ value: String(n), label: "★".repeat(n) }));
const KIND_OPTIONS = OPPORTUNITY_KINDS.map((k) => ({ value: k, label: OPPORTUNITY_KIND_LABELS[k] }));

interface DetailHeaderProps {
  opportunity: Opportunity;
  onPatch: (body: OpportunityUpdate) => void;
  /** Edit the employer itself (rename, website) — every role at it follows. */
  onPatchCompany: (companyId: number, body: CompanyUpdate) => void;
}

/** Click-to-edit employer, using the typeahead instead of a bare text input.
 *
 * Kept local rather than folded into DetailInlineField: that component owns
 * plain text/url/select editors, and pushing a data-fetching combobox into it
 * would make every other field pay for a query it doesn't use. */
function CompanyField({
  company,
  onPatch,
  onPatchCompany,
}: {
  company: Company | null;
  onPatch: (body: OpportunityUpdate) => void;
  onPatchCompany: (companyId: number, body: CompanyUpdate) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(company?.name ?? "");

  if (!editing) {
    return (
      <div className="flex flex-col gap-1 text-sm">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">Company</span>
        <button
          type="button"
          onClick={() => {
            setDraft(company?.name ?? "");
            setEditing(true);
          }}
          className="rounded px-2 py-1 text-left hover:bg-slate-100"
        >
          <span className={company ? "" : "text-slate-400"}>
            {company?.name ?? UNKNOWN_COMPANY_LABEL}
          </span>
        </button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1 text-sm">
      <span className="text-xs font-medium uppercase tracking-wide text-slate-500">Company</span>
      <CompanyCombobox
        autoFocus
        value={draft}
        onChange={setDraft}
        current={company}
        onRename={(id, name) => {
          onPatchCompany(id, { name });
          setEditing(false);
        }}
      />
      <div className="flex gap-2">
        <button
          type="button"
          className="rounded bg-slate-800 px-2 py-1 text-xs text-white"
          onClick={() => {
            // Blank clears the employer — no company row is created or deleted,
            // because an unknown employer is the absence of one.
            onPatch({ company_name: draft.trim() || null });
            setEditing(false);
          }}
        >
          Save
        </button>
        <button
          type="button"
          className="rounded px-2 py-1 text-xs text-slate-500"
          onClick={() => setEditing(false)}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

export default function DetailHeader({
  opportunity,
  onPatch,
  onPatchCompany,
}: DetailHeaderProps) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
        <CompanyField
          company={opportunity.company}
          onPatch={onPatch}
          onPatchCompany={onPatchCompany}
        />
        <DetailInlineField
          label="Job title"
          value={opportunity.job_title}
          onSave={(v) => onPatch({ job_title: v })}
        />
        <DetailInlineField
          label="Status"
          type="select"
          allowClear={false}
          value={opportunity.status}
          options={STATUS_OPTIONS}
          onSave={(v) => v && onPatch({ status: v as Status })}
        />
        <DetailInlineField
          label="Salary"
          value={opportunity.salary}
          placeholder="e.g. $180k base"
          onSave={(v) => onPatch({ salary: v })}
        />
        <DetailInlineField
          label="Excitement"
          type="select"
          value={opportunity.excitement === null ? null : String(opportunity.excitement)}
          options={EXCITEMENT_OPTIONS}
          onSave={(v) => onPatch({ excitement: v === null ? null : Number(v) })}
        />
        {/* A website belongs to the employer, not to one role, so it saves via
            the company. With no employer there is nothing to hang it on. */}
        <DetailInlineField
          label="Company URL"
          type="url"
          value={opportunity.company?.url ?? null}
          placeholder={opportunity.company ? undefined : "set a company first"}
          onSave={(v) => opportunity.company && onPatchCompany(opportunity.company.id, { url: v })}
        />
        <DetailInlineField
          label="JD URL"
          type="url"
          value={opportunity.jd_url}
          onSave={(v) => onPatch({ jd_url: v })}
        />
        <DetailInlineField
          label="Location"
          value={opportunity.location}
          onSave={(v) => onPatch({ location: v })}
        />
        <DetailInlineField
          label="Work mode"
          type="select"
          value={opportunity.work_mode}
          options={WORK_MODE_OPTIONS}
          onSave={(v) => onPatch({ work_mode: v as WorkMode | null })}
        />
        <DetailInlineField
          label="Lead source"
          type="select"
          value={opportunity.source}
          options={SOURCE_OPTIONS}
          onSave={(v) => onPatch({ source: v as OpportunitySource | null })}
        />
        {/* Reference rows hold material that isn't a role — resume variants,
            skills-and-gaps, talking points. Marking one here keeps it out of
            the grid and funnel without anyone hand-running SQL, and works for
            any future reference container (job boards, prep material). */}
        <DetailInlineField
          label="Row type"
          type="select"
          value={opportunity.kind}
          options={KIND_OPTIONS}
          onSave={(v) => onPatch({ kind: (v ?? "pipeline") as OpportunityKind })}
        />
      </div>
      <div className="mt-4 border-t border-slate-100 pt-4">
        <DetailInlineField
          label="Opportunity notes"
          type="textarea"
          rows={2}
          value={opportunity.notes}
          placeholder="Free-text notes about this opportunity…"
          onSave={(v) => onPatch({ notes: v })}
        />
      </div>
    </div>
  );
}

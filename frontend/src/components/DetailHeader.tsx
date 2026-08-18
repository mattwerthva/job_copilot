// Opportunity detail header — company, title, status, salary, excitement,
// links, plus a few extra facts (location/work mode/lead source/notes).
// Every field is inline-editable via DetailInlineField; edits PATCH only the
// changed field (PRD §7B).
//
// OWNER: WP2.2 — do not edit from other screens.

import type { Opportunity, OpportunityUpdate } from "../lib/api";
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
}

export default function DetailHeader({ opportunity, onPatch }: DetailHeaderProps) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
        <DetailInlineField
          label="Company"
          value={opportunity.company}
          allowClear={false}
          onSave={(v) => onPatch({ company: v ?? opportunity.company })}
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
        <DetailInlineField
          label="Company URL"
          type="url"
          value={opportunity.company_url}
          onSave={(v) => onPatch({ company_url: v })}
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

// Job description panel — jd_blurb + jd_text. The app owns the JD (not
// Granola); both fields are inline-editable and PATCH independently.
//
// OWNER: WP2.2 — do not edit from other screens.

import type { Opportunity, OpportunityUpdate } from "../lib/api";
import DetailInlineField from "./DetailInlineField";

interface JdPanelProps {
  opportunity: Opportunity;
  onPatch: (body: OpportunityUpdate) => void;
}

export default function JdPanel({ opportunity, onPatch }: JdPanelProps) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="mb-3 text-sm font-semibold text-slate-700">Job description</h2>
      <div className="flex flex-col gap-4">
        <DetailInlineField
          label="Blurb"
          type="textarea"
          rows={2}
          value={opportunity.jd_blurb}
          placeholder="Short summary…"
          onSave={(v) => onPatch({ jd_blurb: v })}
        />
        <DetailInlineField
          label="Full JD text"
          type="textarea"
          rows={10}
          value={opportunity.jd_text}
          placeholder="Paste the full job description…"
          onSave={(v) => onPatch({ jd_text: v })}
        />
      </div>
    </div>
  );
}

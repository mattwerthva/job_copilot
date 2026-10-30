// Where a synced email goes, used by the triage list and the timeline (I3c):
//
//   Attach to…  an existing opportunity (the picker)
//   New…        create an opportunity from the message, then attach it.
//               Prefilled with the sender as the POC; the backend then saves
//               the sender's address on that contact, so their next message
//               matches by address without anyone typing it.
//   Pass        the same create, with status `not_interested` and nothing to
//               fill in. For a role you never pursued: it is on record, and
//               the recruiter's next message about it lands there instead of
//               in triage. One click, because it is undone by a status change.

import { useState } from "react";
import type { Email, EmailAssign, OpportunityCreate, OpportunityListItem } from "../lib/api";
import { DEFAULT_STATUS, STATUSES, STATUS_LABELS, type Status } from "../lib/enums";
import AttachOpportunityPicker from "./AttachOpportunityPicker";

interface EmailAttachControlsProps {
  email: Email;
  opportunities: OpportunityListItem[];
  onAssign: (body: EmailAssign) => void;
  disabled?: boolean;
  pending?: boolean;
}

function senderDomain(address: string | null): string {
  return address?.split("@")[1] ?? "";
}

export default function EmailAttachControls({
  email,
  opportunities,
  onAssign,
  disabled,
  pending,
}: EmailAttachControlsProps) {
  const [creating, setCreating] = useState(false);
  const poc = email.from_name?.trim() || null;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <AttachOpportunityPicker
          opportunities={opportunities.filter((o) => o.id !== email.opportunity_id)}
          disabled={disabled}
          pending={pending && !creating}
          onAttach={(opportunityId) => onAssign({ opportunity_id: opportunityId })}
        />
        <button
          type="button"
          disabled={disabled}
          onClick={() => setCreating(!creating)}
          className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-600 hover:bg-slate-100 disabled:opacity-40"
        >
          {creating ? "Cancel new" : "New…"}
        </button>
        <button
          type="button"
          disabled={disabled}
          title="Not pursuing this role: file it as a Not interested opportunity"
          onClick={() =>
            onAssign({
              new_opportunity: {
                status: "not_interested",
                poc_name: poc,
                // What was pitched, so the record says which role was passed on.
                notes: email.subject ? `Passed on from email: ${email.subject}` : null,
              },
            })
          }
          className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-600 hover:bg-slate-100 disabled:opacity-40"
        >
          Pass
        </button>
      </div>
      {creating && (
        <NewOpportunityForm
          defaultPoc={poc ?? ""}
          domain={senderDomain(email.from_addr)}
          disabled={disabled}
          onSubmit={(body) => {
            onAssign({ new_opportunity: body });
            setCreating(false);
          }}
        />
      )}
    </div>
  );
}

function NewOpportunityForm({
  defaultPoc,
  domain,
  disabled,
  onSubmit,
}: {
  defaultPoc: string;
  domain: string;
  disabled?: boolean;
  onSubmit: (body: OpportunityCreate) => void;
}) {
  const [company, setCompany] = useState("");
  const [pocName, setPocName] = useState(defaultPoc);
  const [title, setTitle] = useState("");
  const [status, setStatus] = useState<Status>(DEFAULT_STATUS);
  const input = "rounded border border-slate-300 px-2 py-1 text-xs";

  return (
    <form
      className="flex flex-wrap items-center gap-2 rounded-md border border-slate-200 bg-slate-50 p-2"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit({
          // Blank means "employer unknown", not a placeholder company.
          company_name: company.trim() || null,
          poc_name: pocName.trim() || null,
          job_title: title.trim() || null,
          status,
        });
      }}
    >
      {/* The domain is a hint, not a prefill: an agency's domain is not the
          employer, which is the mistake the domain rule used to make. */}
      <input
        className={input}
        placeholder={domain ? `Company (sender: ${domain})` : "Company"}
        value={company}
        onChange={(e) => setCompany(e.target.value)}
      />
      <input
        className={input}
        placeholder="POC name"
        value={pocName}
        onChange={(e) => setPocName(e.target.value)}
      />
      <input
        className={input}
        placeholder="Job title"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
      />
      <select className={input} value={status} onChange={(e) => setStatus(e.target.value as Status)}>
        {STATUSES.map((s) => (
          <option key={s} value={s}>
            {STATUS_LABELS[s]}
          </option>
        ))}
      </select>
      <button
        type="submit"
        disabled={disabled}
        className="rounded-md bg-slate-900 px-2 py-1 text-xs font-medium text-white disabled:bg-slate-300"
      >
        Create &amp; attach
      </button>
    </form>
  );
}

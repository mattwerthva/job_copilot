// Granola sync inbox — unassigned meetings with New / Update available /
// Up to date badges, plus attach / create-new / dismiss actions.
// Owned by WP2.3 (Sync screen) — do not edit outside that WP.
//
// Sync semantics (contractual, see PRD §8 + agent_work_packages.md WP2.3):
// "update_available" is a BADGE ONLY. Re-syncing never overwrites an
// attached/dismissed row, so this list intentionally has no "pull update" /
// "overwrite" action — that's Phase 2 reconciliation.

import { useState } from "react";
import type { InboxItem, OpportunityListItem } from "../lib/api";
import { SYNC_STATUS_LABELS, MEETING_TYPE_LABELS, type SyncStatus } from "../lib/enums";
import AttachOpportunityPicker from "./AttachOpportunityPicker";
import Markdown from "./Markdown";
import PocCombobox from "./PocCombobox";
import CompanyCombobox from "./CompanyCombobox";

const BADGE_CLASSES: Record<SyncStatus, string> = {
  new: "bg-emerald-100 text-emerald-800",
  update_available: "bg-amber-100 text-amber-800",
  up_to_date: "bg-slate-100 text-slate-600",
};

function formatDate(iso: string | null): string {
  if (!iso) return "Unknown date";
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

interface SyncInboxListProps {
  items: InboxItem[];
  opportunities: OpportunityListItem[];
  onAttach: (item: InboxItem, opportunityId: number) => void;
  onCreateNew: (item: InboxItem, company: string, pocName: string) => void;
  onDismiss: (item: InboxItem) => void;
  isAttachPending: (itemId: number) => boolean;
  isDismissPending: (itemId: number) => boolean;
}

export default function SyncInboxList({
  items,
  opportunities,
  onAttach,
  onCreateNew,
  onDismiss,
  isAttachPending,
  isDismissPending,
}: SyncInboxListProps) {
  if (items.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-slate-300 px-4 py-6 text-center text-sm text-slate-500">
        Inbox is empty — nothing unassigned right now.
      </p>
    );
  }

  return (
    <ul className="flex flex-col gap-3">
      {items.map((item) => (
        <InboxRow
          key={item.id}
          item={item}
          opportunities={opportunities}
          onAttach={onAttach}
          onCreateNew={onCreateNew}
          onDismiss={onDismiss}
          attachPending={isAttachPending(item.id)}
          dismissPending={isDismissPending(item.id)}
        />
      ))}
    </ul>
  );
}

function InboxRow({
  item,
  opportunities,
  onAttach,
  onCreateNew,
  onDismiss,
  attachPending,
  dismissPending,
}: {
  item: InboxItem;
  opportunities: OpportunityListItem[];
  onAttach: (item: InboxItem, opportunityId: number) => void;
  onCreateNew: (item: InboxItem, company: string, pocName: string) => void;
  onDismiss: (item: InboxItem) => void;
  attachPending: boolean;
  dismissPending: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const [creatingNew, setCreatingNew] = useState(false);
  const [company, setCompany] = useState(item.title ?? "");
  const [pocName, setPocName] = useState("");

  return (
    <li className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="font-medium text-slate-900">{item.title ?? "Untitled meeting"}</h3>
            <span
              className={`rounded-full px-2 py-0.5 text-xs font-medium ${BADGE_CLASSES[item.sync_status]}`}
            >
              {SYNC_STATUS_LABELS[item.sync_status]}
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            {formatDate(item.occurred_at)}
            {item.meeting_type ? ` · ${MEETING_TYPE_LABELS[item.meeting_type]}` : ""}
          </p>
          {/* The Granola folder is the strongest available hint about which
              opportunity this belongs to — leaf names are literally
              "{company} - {POC}". Showing it turns triage from "read the
              summary and guess" into "read one label". */}
          {item.external_folder_name && (
            <p className="mt-1 flex items-center gap-1 text-xs text-slate-600">
              <span aria-hidden="true">📁</span>
              <span className="font-medium">{item.external_folder_name}</span>
            </p>
          )}
        </div>
        {item.web_url && (
          <a
            href={item.web_url}
            target="_blank"
            rel="noreferrer noopener"
            className="shrink-0 text-xs text-slate-500 underline underline-offset-2 hover:text-slate-900"
          >
            Open in Granola
          </a>
        )}
      </div>

      {/* Granola summaries run to several hundred words. Unclamped, a full sync
          turns the inbox into thousands of lines of unscrollable text, so collapse
          by default and let the user expand the one they're triaging. */}
      {item.ai_summary && (
        <div className="mt-2">
          {/* line-clamp needs a block it can truncate, so the clamp lives on a
              wrapper rather than the rendered markdown's many child elements. */}
          <div
            className={`text-sm text-slate-700 ${expanded ? "" : "line-clamp-3 overflow-hidden"}`}
          >
            <Markdown>{item.ai_summary}</Markdown>
          </div>
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="mt-1 text-xs text-slate-500 hover:underline"
          >
            {expanded ? "Show less" : "Show more"}
          </button>
        </div>
      )}

      {item.attendees && item.attendees.length > 0 && (
        <p className="mt-1 text-xs text-slate-500">
          Attendees: {item.attendees.map((a) => a.name ?? a.email ?? "?").join(", ")}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
        <AttachOpportunityPicker
          opportunities={opportunities}
          disabled={attachPending || dismissPending}
          pending={attachPending}
          onAttach={(opportunityId) => onAttach(item, opportunityId)}
        />

        {!creatingNew ? (
          <button
            type="button"
            disabled={attachPending || dismissPending}
            onClick={() => setCreatingNew(true)}
            className="rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Create new opportunity from this
          </button>
        ) : (
          <form
            className="flex w-64 flex-col gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              const trimmedPoc = pocName.trim();
              // Same rule as the manual Add form: the POC is required, the
              // employer is not — a folder often names a person before a client.
              if (trimmedPoc) onCreateNew(item, company.trim(), trimmedPoc);
            }}
          >
            {/* Same typeahead as everywhere else, so a folder-derived name lands
                on the EXISTING employer instead of minting a near-duplicate. */}
            <CompanyCombobox
              value={company}
              onChange={setCompany}
              autoFocus
              placeholder="Company (blank = TBD)"
            />
            {/* Reused across the app — pick an existing POC or add a new one. */}
            <PocCombobox value={pocName} onChange={setPocName} placeholder="POC (recruiter/contact)" />
            <div className="flex items-center gap-1.5">
              <button
                type="submit"
                disabled={attachPending || !pocName.trim()}
                className="rounded-md bg-slate-900 px-2 py-1 text-xs font-medium text-white disabled:cursor-not-allowed disabled:bg-slate-300"
              >
                {attachPending ? "Creating..." : "Create"}
              </button>
              <button
                type="button"
                onClick={() => setCreatingNew(false)}
                className="text-xs text-slate-500 hover:underline"
              >
                Cancel
              </button>
            </div>
          </form>
        )}

        <button
          type="button"
          disabled={attachPending || dismissPending}
          onClick={() => onDismiss(item)}
          className="ml-auto rounded-md px-2 py-1 text-xs font-medium text-slate-500 hover:bg-slate-100 disabled:opacity-50"
        >
          {dismissPending ? "Dismissing..." : "Dismiss"}
        </button>
      </div>
    </li>
  );
}

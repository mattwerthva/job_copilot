// The triage list: mail the Gmail sync admitted but could not place
// (`triage_status = 'unrouted'`, ingest I3b). The ways out of it:
//
//   Attach / New / Pass → assigned (`EmailAttachControls`). The rest of the
//                    Gmail thread follows (the rules own only matched/unrouted
//                    rows), and the attach teaches the rules this sender's
//                    address for every later sync.
//   Personal       → a tombstone: everything but the Gmail id is erased, so it
//                    never comes back. Not undoable, so it asks twice.
//   Ignore sender  → every waiting message from the address is tombstoned, and
//                    future mail from it is never admitted. Also asks twice.
//
// Rows a sync could still route on its own are here too. Leaving one alone is
// a valid choice: once its sender is on an opportunity, the next sync moves it.

import type { Email, EmailAssign, OpportunityListItem } from "../lib/api";
import EmailAttachControls from "./EmailAttachControls";
import ConfirmButton from "./ConfirmButton";

interface TriageListProps {
  emails: Email[];
  opportunities: OpportunityListItem[];
  onAssign: (email: Email, body: EmailAssign) => void;
  onPersonal: (email: Email) => void;
  onIgnoreSender: (address: string) => void;
  /** The one email (or sender) an action is in flight for. */
  pendingId: number | null;
  pendingSender: string | null;
}

function fmt(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export default function TriageList({
  emails,
  opportunities,
  onAssign,
  onPersonal,
  onIgnoreSender,
  pendingId,
  pendingSender,
}: TriageListProps) {
  if (emails.length === 0) {
    return <p className="text-sm text-slate-500">Nothing to triage. Every admitted message has a place.</p>;
  }

  // Counted over the list, so the buttons can say what they are about to do.
  const perThread = new Map<string, number>();
  const perSender = new Map<string, number>();
  for (const e of emails) {
    if (e.thread_id) perThread.set(e.thread_id, (perThread.get(e.thread_id) ?? 0) + 1);
    if (e.from_addr) perSender.set(e.from_addr, (perSender.get(e.from_addr) ?? 0) + 1);
  }

  return (
    <ul className="flex flex-col gap-2">
      {emails.map((email) => {
        const inThread = email.thread_id ? (perThread.get(email.thread_id) ?? 1) : 1;
        const fromSender = email.from_addr ? (perSender.get(email.from_addr) ?? 1) : 0;
        const busy = pendingId === email.id || (email.from_addr !== null && pendingSender === email.from_addr);
        return (
          <li
            key={email.id}
            className={`rounded-md border border-slate-200 bg-white p-3 ${busy ? "opacity-50" : ""}`}
          >
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-xs text-slate-500">
              <span>
                <span className="font-medium text-slate-700">{email.from_name || email.from_addr}</span>
                {email.from_name && email.from_addr && <span> &lt;{email.from_addr}&gt;</span>}
              </span>
              <span>{fmt(email.occurred_at)}</span>
            </div>
            <p className="mt-1 text-sm font-medium">{email.subject || "(no subject)"}</p>
            {email.snippet && <p className="mt-0.5 line-clamp-2 text-sm text-slate-600">{email.snippet}</p>}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              {email.is_bulk && (
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-500">bulk</span>
              )}
              {inThread > 1 && (
                <span
                  className="rounded-full bg-sky-50 px-2 py-0.5 text-[11px] text-sky-700"
                  title="Attaching one moves the others in this thread with it"
                >
                  {inThread} in thread
                </span>
              )}
              <div className="ml-auto flex flex-wrap items-center gap-2">
                <EmailAttachControls
                  email={email}
                  opportunities={opportunities}
                  disabled={busy}
                  pending={pendingId === email.id}
                  onAssign={(body) => onAssign(email, body)}
                />
                <ConfirmButton
                  label="Personal"
                  confirmLabel="Erase — not job mail"
                  title="Not job mail: erases this message's content here; Gmail is untouched"
                  disabled={busy}
                  onConfirm={() => onPersonal(email)}
                />
                {email.from_addr && (
                  <ConfirmButton
                    label="Ignore sender"
                    confirmLabel={
                      fromSender > 1 ? `Ignore — erases ${fromSender} waiting` : "Ignore this address"
                    }
                    title={`Never admit mail from ${email.from_addr} again`}
                    disabled={busy}
                    onConfirm={() => onIgnoreSender(email.from_addr!)}
                  />
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

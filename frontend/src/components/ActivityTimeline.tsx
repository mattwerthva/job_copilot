// Activity timeline — renders the merged discriminated union (notes,
// meetings, emails, status changes), newest first, plus add-note and
// add-email actions (PRD §4 "the activity timeline", §7B).
//
// Render strictly by `event.type`; the switch below is exhaustive (TS `never`
// check) and a stray/unknown variant is surfaced visibly rather than dropped.
//
// OWNER: WP2.2 — do not edit from other screens.

import { useState, type ReactNode } from "react";
import type {
  Contact,
  Email,
  EmailAssign,
  EmailCreate,
  NoteCreate,
  OpportunityListItem,
  TimelineEvent,
} from "../lib/api";
import { MEETING_TYPES, MEETING_TYPE_LABELS, type Kind, type MeetingType } from "../lib/enums";
import Markdown from "./Markdown";
import { ClampedText, Disclosure } from "./CollapsedText";
import EmailAttachControls from "./EmailAttachControls";
import ConfirmButton from "./ConfirmButton";

interface ActivityTimelineProps {
  timeline: TimelineEvent[];
  contacts: Contact[];
  onAddNote: (body: NoteCreate) => void;
  onAddEmail: (body: EmailCreate) => void;
  /** Read this note with the LLM and propose field values (Phase B).
   *
   * A BUTTON, never an effect that fires on render: it makes a paid API call,
   * so it happens when a human asks for it. Same rule the JD fetch follows —
   * and the same reason, that the thing which goes wrong is not an error, it
   * is a plausible wrong answer arriving unasked. */
  onExtractNote?: (noteId: number) => void;
  /** Which note's extraction is in flight, so only that card shows as busy. */
  extractingNoteId?: number | null;
  /** Non-null disables the buttons and explains why (e.g. no API key). */
  extractDisabledReason?: string | null;
  /** Correcting a synced email the rules put here (ingest I3b). Both optional:
   * without them the email cards render read-only. */
  emailActions?: EmailActions;
}

/** Undoing a wrong match: move the email to another opportunity (existing,
 * new, or a passed one), or say it isn't job mail. Moving is an assign, so it
 * also teaches the rules. */
export interface EmailActions {
  opportunities: OpportunityListItem[];
  onMove: (emailId: number, body: EmailAssign) => void;
  onPersonal: (emailId: number) => void;
  pendingEmailId?: number | null;
}

/** Everything the note/meeting cards need to offer extraction. Bundled so the
 * three props travel together rather than being threaded one at a time. */
interface ExtractControls {
  onExtract?: (noteId: number) => void;
  extractingNoteId?: number | null;
  disabledReason?: string | null;
}

function fmt(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export default function ActivityTimeline({
  timeline,
  contacts,
  onAddNote,
  onAddEmail,
  onExtractNote,
  extractingNoteId,
  extractDisabledReason,
  emailActions,
}: ActivityTimelineProps) {
  const extract: ExtractControls = {
    onExtract: onExtractNote,
    extractingNoteId,
    disabledReason: extractDisabledReason,
  };
  const [openForm, setOpenForm] = useState<"none" | "note" | "email">("none");

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-slate-700">Activity</h2>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setOpenForm(openForm === "note" ? "none" : "note")}
            className="rounded bg-slate-900 px-2 py-1 text-xs text-white"
          >
            + Note / meeting
          </button>
          <button
            type="button"
            onClick={() => setOpenForm(openForm === "email" ? "none" : "email")}
            className="rounded bg-slate-900 px-2 py-1 text-xs text-white"
          >
            + Email
          </button>
        </div>
      </div>

      {openForm === "note" && (
        <AddNoteForm
          contacts={contacts}
          onSubmit={(body) => {
            onAddNote(body);
            setOpenForm("none");
          }}
          onCancel={() => setOpenForm("none")}
        />
      )}
      {openForm === "email" && (
        <AddEmailForm
          contacts={contacts}
          onSubmit={(body) => {
            onAddEmail(body);
            setOpenForm("none");
          }}
          onCancel={() => setOpenForm("none")}
        />
      )}

      <ol className="mt-4 flex flex-col gap-3">
        {timeline.length === 0 && <p className="text-sm text-slate-400">No activity yet.</p>}
        {timeline.map((event) => (
          <TimelineRow key={event.id} event={event} extract={extract} emailActions={emailActions} />
        ))}
      </ol>
    </div>
  );
}

function TimelineCard({
  label,
  date,
  accent,
  action,
  children,
}: {
  label: string;
  date: string;
  accent: string;
  /** Optional per-card control, rendered beside the date. */
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <li className={`rounded-md p-3 ${accent}`}>
      <div className="mb-1 flex items-center justify-between text-xs text-slate-500">
        <span className="font-semibold">{label}</span>
        <div className="flex items-center gap-2">
          {action}
          <span>{fmt(date)}</span>
        </div>
      </div>
      {children}
    </li>
  );
}

/** "Extract fields" for one note. Renders nothing when the page did not supply
 * a handler, so the timeline still works everywhere it is used without one. */
function ExtractButton({ noteId, extract }: { noteId: number; extract: ExtractControls }) {
  if (!extract.onExtract) return null;
  const busy = extract.extractingNoteId === noteId;
  const disabled = busy || Boolean(extract.disabledReason);
  return (
    <button
      type="button"
      disabled={disabled}
      title={extract.disabledReason ?? "Read this note and propose field values"}
      onClick={() => extract.onExtract?.(noteId)}
      className="rounded border border-violet-300 px-1.5 py-0.5 text-[11px] text-violet-700 hover:bg-violet-50 disabled:opacity-40"
    >
      {busy ? "Reading…" : "Extract fields"}
    </button>
  );
}

function TimelineRow({
  event,
  extract,
  emailActions,
}: {
  event: TimelineEvent;
  extract: ExtractControls;
  emailActions?: EmailActions;
}) {
  switch (event.type) {
    case "note":
      return (
        <TimelineCard
          label="Note"
          date={event.occurred_at}
          accent="bg-slate-100"
          action={<ExtractButton noteId={event.note.id} extract={extract} />}
        >
          {event.note.title && <p className="font-medium">{event.note.title}</p>}
          {event.note.body && (
            <ClampedText raw={event.note.body}>
              <p className="whitespace-pre-wrap text-sm text-slate-700">{event.note.body}</p>
            </ClampedText>
          )}
        </TimelineCard>
      );
    case "meeting": {
      const meetingLabel = event.note.meeting_type
        ? `Meeting · ${MEETING_TYPE_LABELS[event.note.meeting_type]}`
        : "Meeting";
      return (
        <TimelineCard
          label={meetingLabel}
          date={event.occurred_at}
          accent="bg-indigo-50"
          action={<ExtractButton noteId={event.note.id} extract={extract} />}
        >
          {event.note.title && <p className="font-medium">{event.note.title}</p>}
          {event.note.body && (
            <ClampedText raw={event.note.body}>
              <p className="whitespace-pre-wrap text-sm text-slate-700">{event.note.body}</p>
            </ClampedText>
          )}
          {event.note.ai_summary && (
            <div className="mt-1 text-sm text-slate-500">
              <p className="font-medium text-slate-400">Summary</p>
              {/* Granola summaries average ~2,200 characters here and reach
                  7,600. Rendered whole, a handful of meetings buries every
                  other event on the page. Clamped, the opening line — usually
                  the outcome — stays visible and the timeline stays scannable. */}
              <ClampedText raw={event.note.ai_summary}>
                <Markdown>{event.note.ai_summary}</Markdown>
              </ClampedText>
            </div>
          )}
          {/* The transcript was already being sent to this page and then thrown
              away — nothing rendered it. It averages ~13,600 characters and
              reaches 80,000, so it can only appear closed; but shipping it and
              showing it to nobody was the worse of the two options. */}
          {event.note.transcript && (
            <Disclosure
              label={`Transcript (${event.note.transcript.length.toLocaleString()} characters)`}
            >
              <p className="whitespace-pre-wrap text-xs text-slate-600">
                {event.note.transcript}
              </p>
            </Disclosure>
          )}
          {event.note.attendees && event.note.attendees.length > 0 && (
            <p className="mt-1 text-xs text-slate-400">
              Attendees: {event.note.attendees.map((a) => a.name ?? a.email).filter(Boolean).join(", ")}
            </p>
          )}
        </TimelineCard>
      );
    }
    case "email":
      return <EmailCard email={event.email} date={event.occurred_at} actions={emailActions} />;
    case "status_change":
      return (
        <TimelineCard label="Status change" date={event.occurred_at} accent="bg-emerald-50">
          <p className="text-sm text-slate-700">
            {event.status_change.from_status ? `${event.status_change.from_status} → ` : "Set to "}
            {event.status_change.to_status}
          </p>
        </TimelineCard>
      );
    default: {
      // Exhaustiveness guard: a new TimelineEvent variant must be handled
      // above. If one slips through anyway (e.g. a contract drift at
      // runtime), surface it loudly instead of silently dropping it.
      const unhandled: never = event;
      const asAny = unhandled as TimelineEvent;
      return (
        <li className="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-700">
          Unknown timeline event type: {asAny.type} (id: {asAny.id})
        </li>
      );
    }
  }
}

/** How the email got here, for synced mail. A rule's match is a guess worth
 * being able to see; a person's placement is not. */
const MATCH_LABELS: Record<string, string> = {
  address: "matched by address",
  contact_name: "matched by contact name",
  domain: "matched by domain",
  company_name: "matched by company name",
  thread: "matched by thread",
};

function EmailCard({ email, date, actions }: { email: Email; date: string; actions?: EmailActions }) {
  const synced = email.source === "gmail";
  const matchLabel = email.triage_status === "matched" && email.match_method
    ? MATCH_LABELS[email.match_method]
    : null;
  const busy = actions?.pendingEmailId === email.id;
  return (
    <TimelineCard
      label={synced ? "Email · Gmail" : "Email"}
      date={date}
      accent={`bg-amber-50 ${busy ? "opacity-50" : ""}`}
      action={
        matchLabel && (
          <span
            className="rounded-full bg-white px-1.5 py-0.5 text-[11px] text-slate-500"
            title="The sync placed this. Move it if the rule guessed wrong."
          >
            {matchLabel}
          </span>
        )
      }
    >
      <p className="font-medium">{email.subject || "(no subject)"}</p>
      {email.from_addr && (
        <p className="text-xs text-slate-400">
          From: {email.from_name ? `${email.from_name} <${email.from_addr}>` : email.from_addr}
        </p>
      )}
      {email.body ? (
        <ClampedText raw={email.body}>
          <p className="whitespace-pre-wrap text-sm text-slate-700">{email.body}</p>
        </ClampedText>
      ) : (
        // A synced message is stored thin and its body fetched by the worker
        // once it is attached, so for a moment (or for good, when the message
        // has no text part) Gmail's preview line is all there is.
        email.snippet && (
          <p className="text-sm text-slate-600">
            {email.snippet}
            <span className="ml-1 text-xs text-slate-400">
              {email.body_fetched_at ? "(no text body)" : "(fetching the full message…)"}
            </span>
          </p>
        )
      )}
      {email.notes && <p className="mt-1 text-xs text-slate-500">Note: {email.notes}</p>}
      {synced && actions && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <EmailAttachControls
            email={email}
            opportunities={actions.opportunities}
            disabled={busy}
            pending={busy}
            onAssign={(body) => actions.onMove(email.id, body)}
          />
          <ConfirmButton
            label="Personal"
            confirmLabel="Erase — not job mail"
            title="Not job mail: erases this message's content here; Gmail is untouched"
            disabled={busy}
            onConfirm={() => actions.onPersonal(email.id)}
          />
        </div>
      )}
    </TimelineCard>
  );
}

function AddNoteForm({
  contacts,
  onSubmit,
  onCancel,
}: {
  contacts: Contact[];
  onSubmit: (body: NoteCreate) => void;
  onCancel: () => void;
}) {
  const [kind, setKind] = useState<Kind>("note");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [occurredAt, setOccurredAt] = useState("");
  const [meetingType, setMeetingType] = useState<MeetingType | "">("");
  const [contactId, setContactId] = useState("");

  function submit() {
    if (!body.trim() && !title.trim()) return;
    onSubmit({
      kind,
      title: title.trim() || null,
      body: body.trim() || null,
      occurred_at: occurredAt ? new Date(occurredAt).toISOString() : null,
      contact_id: contactId ? Number(contactId) : null,
      meeting_type: kind === "meeting" && meetingType ? meetingType : null,
    });
    setTitle("");
    setBody("");
    setOccurredAt("");
    setMeetingType("");
    setContactId("");
  }

  return (
    <div className="mb-4 flex flex-col gap-2 rounded border border-slate-200 p-3">
      <div className="flex flex-wrap gap-2">
        <select
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={kind}
          onChange={(e) => setKind(e.target.value as Kind)}
        >
          <option value="note">Note</option>
          <option value="meeting">Meeting</option>
        </select>
        {kind === "meeting" && (
          <select
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            value={meetingType}
            onChange={(e) => setMeetingType(e.target.value as MeetingType)}
          >
            <option value="">Meeting type…</option>
            {MEETING_TYPES.map((m) => (
              <option key={m} value={m}>
                {MEETING_TYPE_LABELS[m]}
              </option>
            ))}
          </select>
        )}
        <input
          type="datetime-local"
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={occurredAt}
          onChange={(e) => setOccurredAt(e.target.value)}
        />
        {contacts.length > 0 && (
          <select
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            value={contactId}
            onChange={(e) => setContactId(e.target.value)}
          >
            <option value="">No contact</option>
            {contacts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </div>
      <input
        className="rounded border border-slate-300 px-2 py-1 text-sm"
        placeholder="Title (optional)"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
      />
      <textarea
        className="rounded border border-slate-300 px-2 py-1 text-sm"
        rows={3}
        placeholder="What happened…"
        value={body}
        onChange={(e) => setBody(e.target.value)}
      />
      <div className="flex gap-2">
        <button type="button" onClick={submit} className="rounded bg-slate-900 px-2 py-1 text-xs text-white">
          Save
        </button>
        <button type="button" onClick={onCancel} className="rounded px-2 py-1 text-xs text-slate-600">
          Cancel
        </button>
      </div>
    </div>
  );
}

function AddEmailForm({
  contacts,
  onSubmit,
  onCancel,
}: {
  contacts: Contact[];
  onSubmit: (body: EmailCreate) => void;
  onCancel: () => void;
}) {
  const [fromAddr, setFromAddr] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [notes, setNotes] = useState("");
  const [occurredAt, setOccurredAt] = useState("");
  const [contactId, setContactId] = useState("");

  function submit() {
    if (!subject.trim() && !body.trim()) return;
    onSubmit({
      from_addr: fromAddr.trim() || null,
      subject: subject.trim() || null,
      body: body.trim() || null,
      notes: notes.trim() || null,
      occurred_at: occurredAt ? new Date(occurredAt).toISOString() : null,
      contact_id: contactId ? Number(contactId) : null,
    });
    setFromAddr("");
    setSubject("");
    setBody("");
    setNotes("");
    setOccurredAt("");
    setContactId("");
  }

  return (
    <div className="mb-4 flex flex-col gap-2 rounded border border-slate-200 p-3">
      <div className="flex flex-wrap gap-2">
        <input
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          placeholder="From address"
          value={fromAddr}
          onChange={(e) => setFromAddr(e.target.value)}
        />
        <input
          type="datetime-local"
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={occurredAt}
          onChange={(e) => setOccurredAt(e.target.value)}
        />
        {contacts.length > 0 && (
          <select
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            value={contactId}
            onChange={(e) => setContactId(e.target.value)}
          >
            <option value="">No contact</option>
            {contacts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </div>
      <input
        className="rounded border border-slate-300 px-2 py-1 text-sm"
        placeholder="Subject"
        value={subject}
        onChange={(e) => setSubject(e.target.value)}
      />
      <textarea
        className="rounded border border-slate-300 px-2 py-1 text-sm"
        rows={3}
        placeholder="Email body…"
        value={body}
        onChange={(e) => setBody(e.target.value)}
      />
      <input
        className="rounded border border-slate-300 px-2 py-1 text-sm"
        placeholder="Your notes about this email (optional)"
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
      />
      <div className="flex gap-2">
        <button type="button" onClick={submit} className="rounded bg-slate-900 px-2 py-1 text-xs text-white">
          Save
        </button>
        <button type="button" onClick={onCancel} className="rounded px-2 py-1 text-xs text-slate-600">
          Cancel
        </button>
      </div>
    </div>
  );
}

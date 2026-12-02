// The single API layer. One typed function per backend endpoint (PRD §6).
//
// FROZEN CONTRACT, mirroring `backend/app/models.py`. Components never
// call `fetch` directly — they call these through TanStack Query, so caching,
// invalidation and error handling stay in one place.
//
// **If a shape changes here, change models.py in the same commit and tell the
// other agents.**

import type {
  AgentRunStatus,
  AgentStepKind,
  BriefStatus,
  ExtractableField,
  Kind,
  MatchMethod,
  MeetingType,
  OpportunitySource,
  OpportunityKind,
  ProposalSkipReason,
  ProposalStatus,
  ProposalTarget,
  Source,
  Status,
  SyncLookback,
  SuggestionKind,
  SuggestionStatus,
  SyncStatus,
  TaskStatus,
  TriageStatus,
  WorkMode,
} from "./enums";

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api";

/** ISO-8601 with an offset, e.g. "2026-08-07T14:32:00+00:00". */
export type IsoDateTime = string;

// ════════════════════════════════════════════════════════════════════════════
// Types (mirror of backend/app/models.py)
// ════════════════════════════════════════════════════════════════════════════

export interface Health {
  status: "ok" | "degraded";
  app_name: string;
  environment: string;
  db_connected: boolean;
  db: string;
  granola_configured: boolean;
  anthropic_configured: boolean;
}

// ── Contacts ────────────────────────────────────────────────────────────────

/** A person, reusable across opportunities (many-to-many). */
export interface Contact {
  id: number;
  name: string;
  title: string | null;
  email: string | null;
  phone: string | null;
  company: string | null;
  notes: string | null;
}

/** A contact as listed on one opportunity (`OpportunityDetail.contacts`).
 * Contacts are shared people: editing one edits it on all
 * `opportunity_count` opportunities. Mirrors `LinkedContactOut`. */
export interface LinkedContact extends Contact {
  opportunity_count: number;
}

export interface ContactCreate {
  name: string;
  title?: string | null;
  email?: string | null;
  phone?: string | null;
  company?: string | null;
  notes?: string | null;
  /** Not a column — also sets opportunities.primary_contact_id for this opp. */
  is_primary?: boolean;
}

/**
 * Person-detail edit. `is_primary` is intentionally NOT here: setting the
 * primary POC is opportunity-scoped now, done via `updateOpportunity` with
 * `primary_contact_id`.
 */
export interface ContactUpdate {
  name?: string; // never null — contacts.name is NOT NULL
  title?: string | null;
  email?: string | null;
  phone?: string | null;
  company?: string | null;
  notes?: string | null;
}

// ── Job descriptions ────────────────────────────────────────────────────────

/** The outcome of a best-effort read of `jd_url`.
 *
 * `ok: false` is a NORMAL outcome, not an error: most job boards block
 * automated readers or render the posting client-side. Show `error` beside the
 * paste box; never treat it as a failed request. Nothing is stored by the
 * fetch — `text` comes back for the human to accept. */
export interface JdFetchResult {
  ok: boolean;
  text: string | null;
  blurb: string | null;
  chars: number;
  error: string | null;
  /** Set alongside `ok: true` when the page looks like a sign-in wall rather
   * than the posting. A hint for the human reading the preview, not a verdict. */
  warning: string | null;
}

/** A synced note that looks like it holds the JD. A proposal, never applied. */
export interface JdSuggestion {
  note_id: number;
  title: string | null;
  occurred_at: IsoDateTime | null;
  chars: number;
}

// ── Companies ───────────────────────────────────────────────────────────────

/** An employer, shared by every role at it (migration 0005).
 *
 * There is NO company named "TBD": an unknown employer is `company: null` on the
 * opportunity. "TBD" is a word this UI prints, never a value it stores — see
 * `lib/display.ts`. */
export interface Company {
  id: number;
  name: string;
  url: string | null;
  blurb: string | null;
}

/** `GET /api/companies` element — adds the blast radius of a rename. */
export interface CompanyListItem extends Company {
  opportunity_count: number;
}

/** `PATCH /api/companies/{id}` — renaming here moves EVERY role at this
 * employer. Repointing one role is `OpportunityUpdate.company_name`. */
export interface CompanyUpdate {
  name?: string;
  url?: string | null;
  blurb?: string | null;
}

// ── Opportunities ───────────────────────────────────────────────────────────

export interface Opportunity {
  id: number;
  /** `reference` rows are not roles — hidden from grid + funnel. */
  kind: OpportunityKind;
  company_id: number | null;
  /** The resolved employer, joined in. `null` means unknown — render "TBD".
   * Mirrors how `primary_contact` resolves `primary_contact_id`. */
  company: Company | null;
  job_title: string | null;
  jd_url: string | null;
  jd_text: string | null;
  jd_blurb: string | null;
  /** FREE TEXT, not numeric: "$180k base", "TBD", a range. */
  salary: string | null;
  location: string | null;
  work_mode: WorkMode | null;
  /** 1–5. */
  excitement: number | null;
  status: Status;
  source: OpportunitySource | null;
  primary_contact_id: number | null;
  notes: string | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

/** `GET /api/opportunities` element — the grid row. */
export interface OpportunityListItem extends Opportunity {
  primary_contact: Contact | null;
  note_count: number;
  email_count: number;
}

/** `GET /api/opportunities/{id}` — the whole tracker page in one payload. */
export interface OpportunityDetail extends Opportunity {
  contacts: LinkedContact[];
  primary_contact: Contact | null;
  /** Newest first. */
  timeline: TimelineEvent[];
}

/** `POST /api/opportunities/{keeper_id}/merge` — fold a duplicate into the
 * keeper (`requirements/018_opportunity_merge.md` §3). `dry_run` runs the same merge
 * and rolls it back, for the armed preview. */
export interface OpportunityMergeRequest {
  duplicate_id: number;
  dry_run?: boolean;
}

/** Rows moved from the duplicate to the keeper, per child table. */
export interface MergeCounts {
  notes: number;
  emails: number;
  chunks: number;
  /** Links the keeper GAINED — a contact already on both is not counted. */
  contacts: number;
  status_changes: number;
  field_proposals: number;
  agent_suggestions: number;
  briefs: number;
}

export interface OpportunityMergeResult {
  dry_run: boolean;
  /** After the merge — on a dry run, as it WOULD be. */
  keeper: Opportunity;
  /** As it was before. Gone unless `dry_run`. */
  duplicate: Opportunity;
  moved: MergeCounts;
  /** Keeper columns that were empty and took the duplicate's value. */
  filled_fields: string[];
  /** The duplicate's pending suggestions that repeated one pending on the keeper. */
  suggestions_dismissed: number;
}

/** Create-with-nothing (PRD §2.4) — since migration 0005, nothing is required:
 * an unknown employer is the absence of a company, not the string "TBD". */
export interface OpportunityCreate {
  /** Resolved by name (reuse an existing employer, else create). Blank or a
   * placeholder like "TBD" means "unknown" and stores nothing. */
  company_name?: string | null;
  job_title?: string | null;
  jd_url?: string | null;
  jd_text?: string | null;
  jd_blurb?: string | null;
  salary?: string | null;
  location?: string | null;
  work_mode?: WorkMode | null;
  excitement?: number | null;
  status?: Status;
  kind?: OpportunityKind;
  source?: OpportunitySource | null;
  notes?: string | null;
  /**
   * Convenience field, NOT a column. When set, the backend resolves a primary
   * POC by name (case-insensitive: reuse existing contact, else create one) and
   * links it. Required by the Add-Opportunity form; optional here so
   * programmatic/AI ingest can defer it.
   */
  poc_name?: string | null;
}

/**
 * PATCH body. Omit a key to leave the column alone; send `null` to clear it.
 * Changing `status` auto-logs a status_changes row on the backend.
 */
export interface OpportunityUpdate extends Partial<OpportunityCreate> {
  primary_contact_id?: number | null;
}

// ── Notes & meetings (single-table inheritance) ─────────────────────────────

export interface Attendee {
  name: string | null;
  email: string | null;
}

export interface Note {
  id: number;
  /** null = unassigned ingest-inbox item. */
  opportunity_id: number | null;
  kind: Kind;
  contact_id: number | null;
  title: string | null;
  body: string | null;
  ai_summary: string | null;
  occurred_at: IsoDateTime | null;
  // meeting-only (null when kind === "note")
  meeting_type: MeetingType | null;
  attendees: Attendee[] | null;
  transcript: string | null;
  // provenance
  source: Source;
  external_id: string | null;
  source_updated_at: IsoDateTime | null;
  /**
   * Leaf folder the source filed this note under. For Granola these are named
   * `{company} - {POC}`, so they HINT at the right opportunity — the id is the
   * identity, the name is a cache refreshed each sync.
   */
  external_folder_id: string | null;
  external_folder_name: string | null;
  /** Deep link back to the note in Granola. */
  web_url: string | null;
  dismissed_at: IsoDateTime | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

/** `GET /api/granola/inbox` element — a Note plus its Sync-screen badge. */
/** An opportunity already filed under this note's Granola folder. A proposal —
 * an exact folder-id match is high confidence, but attaching is expensive to
 * undo, so the human still clicks. */
export interface FolderMatch {
  opportunity_id: number;
  label: string;
  status: Status;
}

/** Company / role / POC read off the folder name, to prefill create-new.
 * Never written automatically — a folder name is a hand-maintained convention. */
export interface FolderPrefill {
  company_name: string | null;
  job_title: string | null;
  poc_name: string | null;
}

export interface InboxItem extends Note {
  sync_status: SyncStatus;
  /** Opportunities already filed under this note's folder. A LIST, not one
   * value: folder → opportunity is not 1:1 (migration 0006). Empty is normal. */
  folder_matches: FolderMatch[];
  /** Company / role / POC parsed from the folder name, for the create form. */
  folder_prefill: FolderPrefill | null;
}

export interface NoteCreate {
  kind?: Kind;
  contact_id?: number | null;
  title?: string | null;
  body?: string | null;
  ai_summary?: string | null;
  occurred_at?: IsoDateTime | null;
  meeting_type?: MeetingType | null;
  attendees?: Attendee[] | null;
  transcript?: string | null;
  source?: Source;
  external_id?: string | null;
  source_updated_at?: IsoDateTime | null;
  external_folder_id?: string | null;
  external_folder_name?: string | null;
  web_url?: string | null;
}

/** Setting `opportunity_id` attaches the note; `null` detaches it to the inbox. */
export interface NoteUpdate extends Partial<Omit<NoteCreate, "source" | "external_id">> {
  opportunity_id?: number | null;
  dismissed_at?: IsoDateTime | null;
}

/** Provide EXACTLY one of the two (the backend 422s otherwise). */
export interface NoteAttachRequest {
  opportunity_id?: number | null;
  new_opportunity?: OpportunityCreate | null;
}

export interface NoteAttachResult {
  note: Note;
  opportunity: Opportunity;
  created_opportunity: boolean;
}

// ── Emails (manual for MVP) ─────────────────────────────────────────────────

export interface Email {
  id: number;
  opportunity_id: number | null;
  contact_id: number | null;
  from_addr: string | null;
  subject: string | null;
  /** The email's own text. */
  body: string | null;
  /** Matt's annotation ABOUT the email. */
  notes: string | null;
  occurred_at: IsoDateTime | null;
  source: Source;
  external_id: string | null;
  created_at: IsoDateTime;
  // ── Gmail sync (ingest I3). Manual rows leave these empty.
  thread_id: string | null;
  from_name: string | null;
  /** To and Cc, as sent. */
  to_addrs: string[];
  /** Gmail's preview line: all a thin record has until its body is fetched. */
  snippet: string | null;
  is_bulk: boolean;
  triage_status: TriageStatus;
  match_method: MatchMethod | null;
  body_fetched_at: IsoDateTime | null;
}

/** Exactly one of the two: an existing opportunity, or one to create from the
 * message ("Attach new"; "Pass" is the same with status `not_interested`). */
export type EmailAssign =
  | { opportunity_id: number; new_opportunity?: never }
  | { opportunity_id?: never; new_opportunity: OpportunityCreate };

export interface EmailAssignResult {
  email: Email;
  /** Other messages in the thread that moved with it. */
  thread_moved: number;
  created_opportunity: boolean;
  /** Contacts given the sender's address because their name matched. */
  contacts_learned: number;
}

export interface IgnoreSenderResult {
  address: string;
  /** Unrouted messages from the sender, turned into tombstones now. */
  tombstoned: number;
}

export interface GmailSyncStatus {
  connected: boolean;
  /** Last successful sync older than 3× the sync interval, or none yet. */
  stale: boolean;
  last_started_at: IsoDateTime | null;
  last_success_at: IsoDateTime | null;
  last_error: string | null;
  last_summary: Record<string, number>;
  unrouted: number;
}

export interface EmailCreate {
  contact_id?: number | null;
  from_addr?: string | null;
  subject?: string | null;
  body?: string | null;
  notes?: string | null;
  occurred_at?: IsoDateTime | null;
  source?: Source;
  external_id?: string | null;
}

export interface EmailUpdate extends Partial<Omit<EmailCreate, "source" | "external_id">> {
  opportunity_id?: number | null;
}

// ── Status history ──────────────────────────────────────────────────────────

export interface StatusChange {
  id: number;
  opportunity_id: number;
  /** null on the first set (row creation). */
  from_status: Status | null;
  to_status: Status;
  changed_at: IsoDateTime;
}

// ── THE ACTIVITY TIMELINE — discriminated union (PRD §4, §7B) ───────────────
//
// The one shape the timeline builder and the detail page must agree on.
//
// Envelope, identical on every variant:
//   type         the discriminator — switch on this
//   id           unique across sources: "<type>:<row id>", e.g. "meeting:12"
//   occurred_at  EFFECTIVE date, and the sort key
//
// Effective date:
//   note / meeting → note.occurred_at  ?? note.created_at
//   email          → email.occurred_at ?? email.created_at
//   status_change  → status_change.changed_at
//
// The list arrives NEWEST FIRST — do not re-sort it.
//
// Rendering tip: `switch (event.type)` narrows the union, so `event.note` /
// `event.email` / `event.status_change` are typed with no casts.

export interface TimelineNoteEvent {
  type: "note";
  id: string;
  occurred_at: IsoDateTime;
  note: Note;
}

export interface TimelineMeetingEvent {
  type: "meeting";
  id: string;
  occurred_at: IsoDateTime;
  note: Note;
}

export interface TimelineEmailEvent {
  type: "email";
  id: string;
  occurred_at: IsoDateTime;
  email: Email;
}

export interface TimelineStatusChangeEvent {
  type: "status_change";
  id: string;
  occurred_at: IsoDateTime;
  status_change: StatusChange;
}

export type TimelineEvent =
  | TimelineNoteEvent
  | TimelineMeetingEvent
  | TimelineEmailEvent
  | TimelineStatusChangeEvent;

// ── Funnel ──────────────────────────────────────────────────────────────────

export interface FunnelBucket {
  status: Status;
  count: number;
}

/** Both lists arrive zero-filled and pre-ordered — render them as-is. */
export interface Funnel {
  pipeline: FunnelBucket[];
  other: FunnelBucket[];
  pipeline_total: number;
  other_total: number;
  total: number;
}

// ── Granola sync ────────────────────────────────────────────────────────────

export interface GranolaSyncItem {
  note_id: number;
  external_id: string;
  title: string | null;
  occurred_at: IsoDateTime | null;
  source_updated_at: IsoDateTime | null;
  sync_status: SyncStatus;
  opportunity_id: number | null;
}

export interface GranolaSyncResult {
  ran_at: IsoDateTime;
  cursor_from: IsoDateTime | null;
  cursor_to: IsoDateTime | null;
  fetched: number;
  new_count: number;
  update_available_count: number;
  up_to_date_count: number;
  items: GranolaSyncItem[];
  /** Non-null when the sync could not run (e.g. no grn_ key). Still a 200. */
  skipped_reason: string | null;
}

// ── Field proposals (Phase B) ───────────────────────────────────────────────

/**
 * One field value an LLM read out of a conversation, waiting for a human.
 *
 * `current_value` is an AUDIT SNAPSHOT of what the column held when the model
 * was asked — deliberately NOT what the review panel renders as "before".
 * That comes live off the `OpportunityDetail` the page already has cached, so
 * the diff and the field editor above it cannot disagree on screen. Rendering
 * this instead would show a strikethrough of a value that is no longer there
 * the moment you edit the field by hand.
 *
 * `evidence` is the verbatim span the value was read from, and it replaces a
 * confidence score: a quote is checkable (the backend drops any proposal whose
 * quote is not in the note) and a number is not.
 */
export interface FieldProposal {
  id: number;
  note_id: number;
  opportunity_id: number;
  /** `company` means `target_id` is a companies.id, not an opportunities.id. */
  target: ProposalTarget;
  target_id: number;
  field: ExtractableField;
  current_value: string | null;
  proposed_value: string;
  evidence: string;
  status: ProposalStatus;
  model: string;
  prompt_version: number;
  /** Set when the agent filed it (Phase E, Commit 2); null for extraction. */
  agent_run_id: number | null;
  created_at: IsoDateTime;
  decided_at: IsoDateTime | null;
  /** Joined from the note, so the panel can say which conversation said this. */
  note_title: string | null;
  note_occurred_at: IsoDateTime | null;
}

/** A verified field that was not worth asking about, and why. */
export interface SkippedProposal {
  field: ExtractableField;
  value: string;
  reason: ProposalSkipReason;
}

/** A field the model returned that failed the evidence check. */
export interface DroppedField {
  field: ExtractableField;
  value: string;
  evidence: string;
  reason: "no_evidence" | "empty_value" | "invalid_enum" | "duplicate_field";
}

/**
 * `POST /api/notes/{id}/extract` — one live model call, and what it became.
 *
 * `dropped` and `skipped` are separate on purpose: a DROP is the evidence
 * check refusing a value the model could not quote, a SKIP is a settled
 * question not being asked again. Collapsing them into one number would hide
 * which half of the pipeline is doing the work.
 */
export interface NoteExtractRun {
  note_id: number;
  created: FieldProposal[];
  /** How many of `created` displaced an earlier pending row for the same field. */
  replaced: number;
  skipped: SkippedProposal[];
  dropped: DroppedField[];
  model: string;
  prompt_version: number;
  input_tokens: number | null;
  output_tokens: number | null;
}

export interface DeleteResult {
  deleted: boolean;
  id: number;
}

// ════════════════════════════════════════════════════════════════════════════
// Transport
// ════════════════════════════════════════════════════════════════════════════

/** Thrown by every function below on a non-2xx response. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
  ) {
    super(`${status}: ${detail}`);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    ...init,
    headers:
      init?.body === undefined
        ? init?.headers
        : { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body?.detail === "string" ? body.detail : JSON.stringify(body?.detail);
    } catch {
      /* non-JSON error body — keep the status text */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const get = <T>(path: string) => request<T>(path);
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) });
const patch = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "PATCH", body: JSON.stringify(body) });
const del = <T>(path: string) => request<T>(path, { method: "DELETE" });

function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null) search.set(k, String(v));
  }
  const s = search.toString();
  return s ? `?${s}` : "";
}

// ════════════════════════════════════════════════════════════════════════════
// Endpoints (PRD §6) — one function per route
// ════════════════════════════════════════════════════════════════════════════

export const getHealth = () => get<Health>("/health");

// ── Opportunities ───────────────────────────────────────────────────────────

/** Grid rows, newest-updated first. Terminal statuses hidden unless asked for. */
export const listOpportunities = (params?: {
  status?: Status;
  include_terminal?: boolean;
  /** Include `kind='reference'` rows — the attach picker wants these. */
  include_reference?: boolean;
}) => get<OpportunityListItem[]>(`/opportunities${qs({ ...params })}`);

export const createOpportunity = (body: OpportunityCreate) =>
  post<Opportunity>("/opportunities", body);

/** The tracker page: opportunity + contacts + merged timeline. */
export const getOpportunity = (id: number) => get<OpportunityDetail>(`/opportunities/${id}`);

/** Partial inline edit. Changing `status` auto-logs to the timeline. */
export const updateOpportunity = (id: number, body: OpportunityUpdate) =>
  patch<Opportunity>(`/opportunities/${id}`, body);

export const deleteOpportunity = (id: number) => del<DeleteResult>(`/opportunities/${id}`);

/** Irreversible unless `dry_run`. 404 if either id is unknown; 409 for the same
 * id twice or a `reference` row against a role. */
export const mergeOpportunity = (keeperId: number, body: OpportunityMergeRequest) =>
  post<OpportunityMergeResult>(`/opportunities/${keeperId}/merge`, body);

// ── Job descriptions ────────────────────────────────────────────────────────

/** Best-effort read of the opportunity's `jd_url`. Stores nothing — the caller
 * shows the result and PATCHes `jd_text` if the human accepts it. */
export const fetchJd = (opportunityId: number) =>
  post<JdFetchResult>(`/opportunities/${opportunityId}/jd/fetch`, {});

/** Synced notes on this row whose title looks like a job description. */
export const listJdSuggestions = (opportunityId: number) =>
  get<JdSuggestion[]>(`/opportunities/${opportunityId}/jd/suggestions`);

// ── Companies ───────────────────────────────────────────────────────────────

/** Every employer with its role count, for the company typeahead. */
export const listCompanies = () => get<CompanyListItem[]>("/companies");

/** Rename an employer (or set its url/blurb) — every role at it follows.
 * To move ONE role to a different employer, PATCH the opportunity instead. */
export const updateCompany = (id: number, body: CompanyUpdate) =>
  patch<Company>(`/companies/${id}`, body);

// ── Contacts ────────────────────────────────────────────────────────────────

/** The whole address book (every person), for the POC typeahead. */
export const listContacts = () => get<Contact[]>("/contacts");

export const createContact = (opportunityId: number, body: ContactCreate) =>
  post<Contact>(`/opportunities/${opportunityId}/contacts`, body);

export const updateContact = (id: number, body: ContactUpdate) =>
  patch<Contact>(`/contacts/${id}`, body);

export const deleteContact = (id: number) => del<DeleteResult>(`/contacts/${id}`);

/** Take a contact off one opportunity; the person and their other links stay. */
export const unlinkContact = (opportunityId: number, contactId: number) =>
  del<DeleteResult>(`/opportunities/${opportunityId}/contacts/${contactId}`);

// ── Notes & meetings ────────────────────────────────────────────────────────

export const createNote = (opportunityId: number, body: NoteCreate) =>
  post<Note>(`/opportunities/${opportunityId}/notes`, body);

/** Edit, or attach/detach by setting `opportunity_id`. */
export const updateNote = (id: number, body: NoteUpdate) => patch<Note>(`/notes/${id}`, body);

export const deleteNote = (id: number) => del<DeleteResult>(`/notes/${id}`);

/** Attach an inbox item to an existing opportunity, or create one from it. */
export const attachNote = (id: number, body: NoteAttachRequest) =>
  post<NoteAttachResult>(`/notes/${id}/attach`, body);

/** Hide an inbox item without deleting it (re-sync will not resurrect it). */
export const dismissNote = (id: number) => post<Note>(`/notes/${id}/dismiss`);

// ── Emails ──────────────────────────────────────────────────────────────────

export const createEmail = (opportunityId: number, body: EmailCreate) =>
  post<Email>(`/opportunities/${opportunityId}/emails`, body);

export const updateEmail = (id: number, body: EmailUpdate) =>
  patch<Email>(`/emails/${id}`, body);

export const deleteEmail = (id: number) => del<DeleteResult>(`/emails/${id}`);

/** Mail the sync admitted but could not place, newest first (ingest I3). */
export const listTriage = () => get<Email[]>(`/emails/triage`);

/** Attach a message by hand. Its thread follows, except messages a person placed. */
export const assignEmail = (id: number, body: EmailAssign) =>
  post<EmailAssignResult>(`/emails/${id}/assign`, body);

/** Not job mail: erases everything but the Gmail id, so the sync skips it for good. */
export const markEmailPersonal = (id: number) => post<Email>(`/emails/${id}/personal`);

/** Never admit mail from this address again; tombstones what is waiting from it. */
export const ignoreSender = (address: string) =>
  post<IgnoreSenderResult>(`/ignored-senders`, { address });

export const getGmailSync = () => get<GmailSyncStatus>(`/gmail/sync`);

/** Ask the worker to sync on its next pass rather than at the interval. */
export const requestGmailSync = () => post<GmailSyncStatus>(`/gmail/sync`);

// ── Field proposals (Phase B) ───────────────────────────────────────────────

/** Pending proposals for one opportunity, oldest conversation first.
 *
 * `include_decided` adds the accepted and rejected rows. The rejected ones are
 * the memory that stops a value being offered again, so reading them back is
 * how "why is it not proposing X?" gets answered. */
export const listProposals = (opportunityId: number, params?: { include_decided?: boolean }) =>
  get<FieldProposal[]>(`/opportunities/${opportunityId}/proposals${qs({ ...params })}`);

/** Write the proposed value through the service layer. 409 if already decided. */
export const acceptProposal = (id: number) => post<FieldProposal>(`/proposals/${id}/accept`);

/** Refuse the value, permanently — this is what stops it being re-proposed. */
export const rejectProposal = (id: number) => post<FieldProposal>(`/proposals/${id}/reject`);

/** Read one note with the LLM and turn the result into proposals.
 *
 * MAKES A PAID API CALL, so it is only ever a button a human presses — never
 * an effect that fires on render, same rule as the JD fetch. 503 when no
 * `ANTHROPIC_API_KEY` is configured; gate the button on
 * `health.anthropic_configured`. */
export const extractNote = (noteId: number) => post<NoteExtractRun>(`/notes/${noteId}/extract`);

// ── Funnel ──────────────────────────────────────────────────────────────────

export const getFunnel = () => get<Funnel>("/funnel");

// ── Granola (read-only) ─────────────────────────────────────────────────────

/**
 * Returns 200 even with no key configured — check `skipped_reason`.
 *
 * `lookback` is the dial: how far back this run reaches. Defaults to
 * `since_last_sync` (the stored cursor); `everything` drops the filter entirely
 * and is the recovery setting.
 */
export const syncGranola = (params?: { lookback?: SyncLookback; force_refresh?: boolean }) =>
  post<GranolaSyncResult>(`/granola/sync${qs({ ...params })}`);

export const getGranolaInbox = (params?: { include_dismissed?: boolean }) =>
  get<InboxItem[]>(`/granola/inbox${qs({ ...params })}`);

// ════════════════════════════════════════════════════════════════════════════
// TanStack Query keys — FROZEN so three frontend agents invalidate consistently
// ════════════════════════════════════════════════════════════════════════════
//
// Rule of thumb after any mutation:
//   create/update/delete an opportunity → invalidate `opportunities` + `funnel`
//   note / email / attach / dismiss     → invalidate `opportunity(id)` (its
//                                         timeline lives there) + `inbox`
//   status change                       → invalidate `opportunities`, `funnel`
//                                         and `opportunity(id)`
//   accept a field proposal             → invalidate `proposals(id)` PLUS what
//                                         the write touched: `opportunity(id)`,
//                                         or for a company_blurb also
//                                         `companies` + `opportunities`, since
//                                         an employer is shared by every role
//                                         at it. Invalidate what the write
//                                         touched, not what the button is near.

// ── Chat (Phase C, Commit 3) ────────────────────────────────────────────────
//
// Scope is TWO ID ARRAYS, not a two-valued enum. Empty on both = the whole
// corpus (~494K tokens). The two lists are a UNION — "this opportunity, plus
// that unattached note" — not an intersection.
//
// Scope is fixed when the thread is created and never widened: a cached prefix
// survives only while the bytes ahead of the breakpoint are identical, so a
// thread that grew its own context would rebuild the prefix every turn and
// never read the cache once. "Ask about something else" starts a new thread.

export interface ChatThread {
  id: number;
  title: string | null;
  scope_opportunity_ids: number[];
  scope_note_ids: number[];
  message_count: number;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

export interface ChatThreadCreate {
  title?: string | null;
  scope_opportunity_ids?: number[];
  scope_note_ids?: number[];
}

export interface ChatMessage {
  id: number;
  thread_id: number;
  role: string;
  content: string;
  model: string | null;
  prompt_version: number | null;
  /** The UNCACHED REMAINDER, not the prompt size. Total = this + cache_read +
   *  cache_creation. */
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_creation_tokens: number | null;
  created_at: IsoDateTime;
}

/** What a thread will cost BEFORE the first question is sent. Shown in the UI
 *  because discovering a $2.47 first turn on a bill rather than in the
 *  interface is how a cost decision gets made by accident. */
export interface ChatEstimate {
  notes: number;
  chars: number;
  estimated_tokens: number;
  estimated_first_turn_usd: number;
  missing_opportunity_ids: number[];
  missing_note_ids: number[];
}

export function listChatThreads(): Promise<ChatThread[]> {
  return request<ChatThread[]>("/chat/threads");
}

export function createChatThread(body: ChatThreadCreate): Promise<ChatThread> {
  return request<ChatThread>("/chat/threads", { method: "POST", body: JSON.stringify(body) });
}

export function estimateChatContext(body: ChatThreadCreate): Promise<ChatEstimate> {
  return request<ChatEstimate>("/chat/estimate", { method: "POST", body: JSON.stringify(body) });
}

/** Ask with retrieval instead of the full scope.
 *
 *  Phase C measured both: retrieval halves time-to-first-token and COSTS more,
 *  because a per-question context forfeits the cached prefix. Which matters
 *  depends on the question, so it is a per-question choice. */
export function listChatMessages(threadId: number): Promise<ChatMessage[]> {
  return request<ChatMessage[]>(`/chat/threads/${threadId}/messages`);
}

// ── Agent runs (Phase E, Commit 1) ──────────────────────────────────────────
//
// `POST /api/agent/runs` streams SSE (read with `postSse`), so there is no
// request function here — only the shapes. The model decides which tools to
// call; these frames are how the UI shows each decision as it happens.
//
//   start → (token | tool_call | tool_result)* → done | error
//
// A stream that ends without `done` or `error` is a failure by construction,
// same rule as the brief and chat.

/** Mirrors `AgentRunRequest` in models.py. Omit `allowlist` for every tool,
 *  the two write tools included (they only file rows a person decides on). */
export interface AgentRunRequest {
  prompt: string;
  allowlist?: string[];
}

export interface AgentStartFrame {
  run_id: number;
  allowlist: string[];
}

export interface AgentToolCallFrame {
  iteration: number;
  /** The `tool_use_id` — pairs this call with its `tool_result` frame. */
  id: string;
  name: string;
  input: unknown;
}

/** That a tool ran and how it went — not its text, which stays in the trace. */
export interface AgentToolResultFrame {
  iteration: number;
  id: string;
  name: string;
  is_error: boolean;
  /** not_allowed | unknown_tool | invalid_input | tool_error | exception */
  error: string | null;
  chars: number;
  duration_ms: number;
}

export interface AgentUsage {
  /** The UNCACHED remainder, summed over every model call in the run. */
  input_tokens: number;
  output_tokens: number;
  cache_read_input_tokens: number;
  cache_creation_input_tokens: number;
}

export interface AgentDoneFrame {
  run_id: number;
  status: AgentRunStatus;
  /** Model calls made. Equal to the cap when `status` is `cap_hit`. */
  iterations: number;
  usage: AgentUsage;
  error: string | null;
}

// Run history (1c). Mirrors `AgentRunOut` / `AgentStepOut` / `AgentRunDetail`.

export interface AgentRun {
  id: number;
  task_id: number | null;
  prompt: string;
  allowlist: string[];
  model: string;
  max_iterations: number;
  status: AgentRunStatus;
  iterations: number;
  /** The UNCACHED remainder, summed over the run. */
  input_tokens: number;
  output_tokens: number;
  cache_read_input_tokens: number;
  cache_creation_input_tokens: number;
  final_text: string | null;
  error: string | null;
  started_at: IsoDateTime;
  finished_at: IsoDateTime | null;
}

/** A model call or a tool call; the other kind's columns are null. */
export interface AgentStep {
  seq: number;
  iteration: number;
  kind: AgentStepKind;
  duration_ms: number;
  stop_reason: string | null;
  text: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_input_tokens: number | null;
  cache_creation_input_tokens: number | null;
  tool_name: string | null;
  tool_use_id: string | null;
  tool_input: Record<string, unknown> | null;
  /** In full — what the model saw. */
  result: string | null;
  result_chars: number | null;
  is_error: boolean | null;
  error: string | null;
}

export interface AgentRunDetail extends AgentRun {
  steps: AgentStep[];
}

export function listAgentRuns(): Promise<AgentRun[]> {
  return request<AgentRun[]>("/agent/runs");
}

export function getAgentRun(id: number): Promise<AgentRunDetail> {
  return request<AgentRunDetail>(`/agent/runs/${id}`);
}

// ── The sweep's trigger (026 S6) ──────────────────────────────────────────────
// Not streamed: POST only queues the sweep for the worker. Its run, once
// started, is an ordinary entry in run history (`run_id`).

/** Mirrors `SweepStatus` in models.py. `task_status` null = never requested. */
export interface SweepStatus {
  task_id: number | null;
  task_status: TaskStatus | null;
  task_error: string | null;
  requested_at: IsoDateTime | null;
  updated_at: IsoDateTime | null;
  run_id: number | null;
  started_today: number;
  daily_limit: number;
}

export const getSweep = () => get<SweepStatus>(`/agent/sweep`);

/** Queue one sweep. A no-op while one is waiting or running; 429 past the
 *  daily limit, 503 without an Anthropic key. */
export const requestSweep = () => post<SweepStatus>(`/agent/sweep`);

export interface AgentErrorFrame {
  /** null when the run failed before it could be recorded. */
  run_id: number | null;
  message: string;
}

// ── Stored prep briefs (migration 0013) ─────────────────────────────────────
// The brief itself still streams (`useBriefStream`); this is the record of
// every one written, read back so a visit does not have to pay for a new one.

/** Mirrors `BriefChanges` — what moved on the opportunity since a brief. */
export interface BriefChanges {
  notes_added: number;
  notes_changed: number;
  notes_removed: number;
  emails_added: number;
}

/** Mirrors `BriefOut`. `input_tokens` is the uncached remainder. */
export interface Brief {
  id: number;
  opportunity_id: number;
  status: BriefStatus;
  text: string;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_input_tokens: number | null;
  cache_creation_input_tokens: number | null;
  notes_read: number;
  emails_read: number;
  dropped_transcripts: number[];
  estimated_tokens: number;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  changes_since: BriefChanges;
}

/** Newest first, failures included. */
export function listBriefs(opportunityId: number): Promise<Brief[]> {
  return request<Brief[]>(`/opportunities/${opportunityId}/briefs`);
}

// ── Agent suggestions (Phase E, Commit 2) ───────────────────────────────────
// Work items the agent files with `suggest_action`. Nothing changes until a
// person marks one done; only a status change writes, through the same
// service call as the form.

/** Mirrors `SuggestionEvidence`: exactly one of `note_id` / `email_id` is set.
 *  Email evidence (026 S4) is newer; older rows cite a note only. */
export interface SuggestionEvidence {
  note_id: number | null;
  email_id: number | null;
  quote: string;
}

/** Mirrors `SuggestionOut`. */
export interface Suggestion {
  id: number;
  opportunity_id: number;
  agent_run_id: number | null;
  kind: SuggestionKind;
  title: string;
  rationale: string;
  evidence: SuggestionEvidence[];
  /** Kind-specific; a status change carries `to_status`. */
  payload: { to_status?: Status };
  status: SuggestionStatus;
  created_at: IsoDateTime;
  resolved_at: IsoDateTime | null;
  company: string | null;
  job_title: string | null;
  opportunity_status: Status;
}

/** Pending, oldest first — one opportunity's, or the whole pipeline's. */
export function listSuggestions(opportunityId?: number): Promise<Suggestion[]> {
  const query = opportunityId === undefined ? "" : `?opportunity_id=${opportunityId}`;
  return request<Suggestion[]>(`/suggestions${query}`);
}

/** Mark done; a status change is written first. */
export const acceptSuggestion = (id: number) => post<Suggestion>(`/suggestions/${id}/accept`);

/** Refuse it; suppresses a repeat until something new happens. */
export const dismissSuggestion = (id: number) => post<Suggestion>(`/suggestions/${id}/dismiss`);

export const queryKeys = {
  health: ["health"] as const,
  opportunities: (params?: {
    status?: Status;
    include_terminal?: boolean;
    include_reference?: boolean;
  }) =>
    ["opportunities", params ?? {}] as const,
  opportunity: (id: number) => ["opportunity", id] as const,
  companies: ["companies"] as const,
  jdSuggestions: (id: number) => ["jd-suggestions", id] as const,
  proposals: (id: number) => ["proposals", id] as const,
  contacts: ["contacts"] as const,
  funnel: ["funnel"] as const,
  inbox: (params?: { include_dismissed?: boolean }) => ["granola-inbox", params ?? {}] as const,
  /** Unrouted Gmail messages (ingest I3). */
  triage: ["email-triage"] as const,
  gmailSync: ["gmail-sync"] as const,
  chatThreads: ["chat-threads"] as const,
  briefs: (opportunityId: number) => ["briefs", opportunityId] as const,
  /** Prefix-matches every suggestions list, so one invalidation reaches the
   *  pipeline-wide list and each opportunity's. */
  suggestions: (opportunityId?: number) =>
    (opportunityId === undefined ? ["suggestions"] : ["suggestions", opportunityId]) as readonly unknown[],
  agentRuns: ["agent-runs"] as const,
  agentRun: (id: number) => ["agent-run", id] as const,
  sweep: ["agent-sweep"] as const,
  chatMessages: (id: number) => ["chat-messages", id] as const,
};

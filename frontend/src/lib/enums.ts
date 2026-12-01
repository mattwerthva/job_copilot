// Shared closed sets — the TS mirror of `backend/app/enums.py`.
//
// FROZEN CONTRACT. These are kept in sync BY HAND, deliberately: the
// sets are tiny and a codegen step would be more machinery than the problem
// deserves. `backend/tests/test_contracts.py::test_enum_values_are_frozen`
// asserts the Python side, so a drift shows up as a failing backend test.
//
// **If you change anything here, change enums.py in the same commit.**
//
// Pattern: a `const` array (runtime — for dropdowns and iteration) plus a union
// type derived from it (compile time). One source, both worlds.

// ── Status (PRD §5) ─────────────────────────────────────────────────────────

/** Funnel columns, left → right. Order is meaningful; render as-is. */
export const PIPELINE_STATUSES = [
  "bookmark",
  "applied",
  "screening",
  "interviewing",
  "no_response",
] as const;

/** Terminal / parked. Hidden from the grid by default; collapsed into "other". */
export const TERMINAL_STATUSES = [
  "negotiating",
  "on_hold",
  "not_interested",
  "recruiter_looking",
  "not_selected",
  "archived",
] as const;

export const STATUSES = [...PIPELINE_STATUSES, ...TERMINAL_STATUSES] as const;

export type PipelineStatus = (typeof PIPELINE_STATUSES)[number];
export type TerminalStatus = (typeof TERMINAL_STATUSES)[number];
export type Status = (typeof STATUSES)[number];

export const DEFAULT_STATUS: Status = "bookmark";

export function isTerminal(status: Status): boolean {
  return (TERMINAL_STATUSES as readonly string[]).includes(status);
}

/** Human labels for the funnel bar, grid and status dropdowns. */
export const STATUS_LABELS: Record<Status, string> = {
  bookmark: "Bookmark",
  applied: "Applied",
  screening: "Screening",
  interviewing: "Interviewing",
  negotiating: "Negotiating",
  on_hold: "On hold",
  not_interested: "Not interested",
  recruiter_looking: "Recruiter looking",
  not_selected: "Not selected",
  no_response: "No response",
  archived: "Archived",
};

// ── Notes / meetings ────────────────────────────────────────────────────────

/** `notes.kind` — single-table inheritance discriminator. */
export const KINDS = ["note", "meeting"] as const;
export type Kind = (typeof KINDS)[number];

/** `notes.meeting_type` — only set when kind === "meeting". */
export const MEETING_TYPES = ["in_person", "zoom", "teams", "phone", "other"] as const;
export type MeetingType = (typeof MEETING_TYPES)[number];

export const MEETING_TYPE_LABELS: Record<MeetingType, string> = {
  in_person: "In person",
  zoom: "Zoom",
  teams: "Teams",
  phone: "Phone",
  other: "Other",
};

// ── Opportunity fields ──────────────────────────────────────────────────────

export const WORK_MODES = ["remote", "hybrid", "onsite"] as const;
export type WorkMode = (typeof WORK_MODES)[number];

export const WORK_MODE_LABELS: Record<WorkMode, string> = {
  remote: "Remote",
  hybrid: "Hybrid",
  onsite: "Onsite",
};

/** `opportunities.source` — how the LEAD arrived. Not provenance. */
export const OPPORTUNITY_SOURCES = ["recruiter", "inbound", "referral", "job_board"] as const;
export type OpportunitySource = (typeof OPPORTUNITY_SOURCES)[number];

export const OPPORTUNITY_SOURCE_LABELS: Record<OpportunitySource, string> = {
  recruiter: "Recruiter",
  inbound: "Inbound",
  referral: "Referral",
  job_board: "Job board",
};

// ── Provenance ──────────────────────────────────────────────────────────────

/**
 * PROVENANCE — which writer created the row (`notes.source`, `emails.source`).
 * notes:  manual | granola | email | llm
 * emails: manual | gmail
 * Distinct from OpportunitySource above.
 */
export const SOURCES = ["manual", "granola", "email", "llm", "gmail"] as const;
export type Source = (typeof SOURCES)[number];

// ── Granola sync ────────────────────────────────────────────────────────────

/**
 * `opportunities.kind` — single-table inheritance discriminator.
 * `reference` rows hold material that is not a role (resume variants, skills
 * and gaps, talking points). Hidden from the grid and funnel; still offered in
 * the attach picker, since filing a profile note there is the point.
 */
export const OPPORTUNITY_KINDS = ["pipeline", "reference"] as const;
export type OpportunityKind = (typeof OPPORTUNITY_KINDS)[number];

export const OPPORTUNITY_KIND_LABELS: Record<OpportunityKind, string> = {
  pipeline: "Opportunity",
  reference: "Reference",
};

/** Badge shown per inbox item on the Sync screen (PRD §7C). */
export const SYNC_STATUSES = ["new", "update_available", "up_to_date"] as const;
export type SyncStatus = (typeof SYNC_STATUSES)[number];

// `update_available` reads "Updated" because sync now APPLIES the change rather
// than only noticing it. The enum value is unchanged (it's persisted in
// notes.sync_status and mirrored in enums.py) — only the display string moved.
export const SYNC_STATUS_LABELS: Record<SyncStatus, string> = {
  new: "New",
  update_available: "Updated",
  up_to_date: "Up to date",
};

/** How far back "Sync now" reaches — the lookback dial (PRD §8). */
export const SYNC_LOOKBACKS = ["since_last_sync", "7d", "90d", "everything"] as const;
export type SyncLookback = (typeof SYNC_LOOKBACKS)[number];

export const SYNC_LOOKBACK_LABELS: Record<SyncLookback, string> = {
  since_last_sync: "since last sync",
  "7d": "last 7 days",
  "90d": "last 90 days",
  everything: "everything",
};

// ── Timeline ────────────────────────────────────────────────────────────────

/** Discriminator for the merged activity timeline (see `TimelineEvent` in api.ts). */
export const TIMELINE_EVENT_TYPES = ["note", "meeting", "email", "status_change"] as const;
export type TimelineEventType = (typeof TIMELINE_EVENT_TYPES)[number];

// ── Field proposals (Phase B) ───────────────────────────────────────────────

/**
 * Which column an LLM proposal may target. A CLOSED SET on purpose: it rides
 * in the extraction request as a JSON-Schema enum, so the model is
 * structurally incapable of proposing a column with no home here.
 *
 * `company_blurb` is the odd one — it targets `companies.blurb`, not an
 * `opportunities` column. The backend records which table it means on the
 * proposal row (`target`), so nothing on this side has to know the mapping.
 *
 * Positional mirror of `ExtractableField` in `backend/app/enums.py`; nothing
 * checks the two agree, so new members are appended in both, never inserted.
 */
export const EXTRACTABLE_FIELDS = [
  "job_title",
  "location",
  "work_mode",
  "salary",
  "source",
  "company_blurb",
  "jd_url",
  "jd_text",
] as const;
export type ExtractableField = (typeof EXTRACTABLE_FIELDS)[number];

export const EXTRACTABLE_FIELD_LABELS: Record<ExtractableField, string> = {
  job_title: "Job title",
  location: "Location",
  work_mode: "Work mode",
  salary: "Salary",
  source: "Lead source",
  company_blurb: "Company blurb",
  jd_url: "JD link",
  jd_text: "Job description",
};

/** Which table an accepted proposal writes to. */
export const PROPOSAL_TARGETS = ["opportunity", "company"] as const;
export type ProposalTarget = (typeof PROPOSAL_TARGETS)[number];

/**
 * Where a proposal is in the human gate. A `rejected` row IS the memory that
 * stops the value being offered again — there is no second table — so the
 * review panel must never treat rejecting as merely dismissing.
 */
export const PROPOSAL_STATUSES = ["pending", "accepted", "rejected"] as const;
export type ProposalStatus = (typeof PROPOSAL_STATUSES)[number];

/** Why a verified field never became a proposal. Shown in the extract summary. */
export const PROPOSAL_SKIP_REASONS = [
  "already_rejected",
  "matches_current",
  "no_target",
  "already_proposed",
] as const;
export type ProposalSkipReason = (typeof PROPOSAL_SKIP_REASONS)[number];

export const PROPOSAL_SKIP_REASON_LABELS: Record<ProposalSkipReason, string> = {
  already_rejected: "already rejected",
  matches_current: "already the current value",
  no_target: "nothing to write to",
  // Another note on the same opportunity is already asking this exact question.
  // Not supersession: identical values, so there is no winner to pick.
  already_proposed: "already proposed from another note",
};

/**
 * How an agent run ended — the `status` on its `done` frame (Phase E, Commit 1).
 * Mirrors `AgentRunStatus` in enums.py. `cap_hit`, `max_tokens` and `refused`
 * are outcomes to SHOW, not errors: a run that hit its iteration cap did partial
 * work and must never be displayed as a finished answer.
 */
export const AGENT_RUN_STATUSES = [
  "running",
  "completed",
  "cap_hit",
  "max_tokens",
  "refused",
  "error",
  "not_run",
] as const;
export type AgentRunStatus = (typeof AGENT_RUN_STATUSES)[number];

/** `tasks.status` — mirrors `TaskStatus`. Served only by the sweep's trigger
 *  (`GET /api/agent/sweep`, 026 S6): the one task a person starts by hand. */
export const TASK_STATUSES = ["pending", "running", "done", "failed"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

/** `agent_steps.kind` — mirrors `AgentStepKind`. Served by the run-history
 *  detail endpoint (Phase E, 1c). */
export const AGENT_STEP_KINDS = ["model", "tool"] as const;
export type AgentStepKind = (typeof AGENT_STEP_KINDS)[number];

/** `briefs.status` — mirrors `BriefStatus` (migration 0013). Only `completed`
 *  is ever shown as the latest brief. */
export const BRIEF_STATUSES = ["running", "completed", "error"] as const;
export type BriefStatus = (typeof BRIEF_STATUSES)[number];

/** `agent_suggestions.kind` — mirrors `SuggestionKind` (Phase E, Commit 2).
 *  Only `status_change` writes anything on accept. */
export const SUGGESTION_KINDS = ["follow_up", "status_change", "prep"] as const;
export type SuggestionKind = (typeof SUGGESTION_KINDS)[number];

export const SUGGESTION_KIND_LABELS: Record<SuggestionKind, string> = {
  follow_up: "Follow up",
  status_change: "Status change",
  prep: "Prep",
};

/** `agent_suggestions.status` — mirrors `SuggestionStatus`. */
export const SUGGESTION_STATUSES = ["pending", "done", "dismissed"] as const;
export type SuggestionStatus = (typeof SUGGESTION_STATUSES)[number];

/** `emails.triage_status` — mirrors `TriageStatus` (migration 0016, ingest
 *  I3). Only `matched` and `assigned` rows have an opportunity; `personal`
 *  and `filtered` are tombstones the API never lists. */
export const TRIAGE_STATUSES = ["matched", "unrouted", "assigned", "personal", "filtered"] as const;
export type TriageStatus = (typeof TRIAGE_STATUSES)[number];

/** `emails.match_method` — mirrors `MatchMethod`. Null while unrouted. */
export const MATCH_METHODS = [
  "address",
  "contact_name",
  "domain",
  "company_name",
  "thread",
  "human",
] as const;
export type MatchMethod = (typeof MATCH_METHODS)[number];

// Shared closed sets — the TS mirror of `backend/app/enums.py`.
//
// FROZEN CONTRACT (WP0.2). These are kept in sync BY HAND, deliberately: the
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
  "applying",
  "applied",
  "interviewing",
  "negotiating",
] as const;

/** Terminal / parked. Hidden from the grid by default; collapsed into "other". */
export const TERMINAL_STATUSES = [
  "on_hold",
  "not_interested",
  "recruiter_looking",
  "not_selected",
  "no_response",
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
  applying: "Applying",
  applied: "Applied",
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

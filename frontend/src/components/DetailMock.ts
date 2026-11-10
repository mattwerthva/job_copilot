// Mock data for the Opportunity detail screen (WP2.2), used ONLY while the
// live endpoints (WP1.1 opportunities/contacts, WP1.2 timeline/notes, WP1.3
// emails) still return 501. Shaped strictly from the frozen types in
// lib/api.ts so the render logic is genuinely exercised, and swapped out
// automatically once the real endpoints land (see OpportunityDetailPage's
// 501-fallback in the query/mutation functions).
//
// Deliberately covers all four TimelineEvent variants: note, meeting, email,
// status_change.

import type {
  Email,
  LinkedContact,
  Note,
  OpportunityDetail,
  StatusChange,
  TimelineEvent,
} from "../lib/api";

function daysAgoIso(daysAgo: number, hour = 10): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - daysAgo);
  d.setUTCHours(hour, 0, 0, 0);
  return d.toISOString();
}

export function buildMockOpportunityDetail(id: number): OpportunityDetail {
  const primaryContact: LinkedContact = {
    id: -1,
    name: "Jordan Ellis",
    title: "Recruiter",
    email: "jordan.ellis@example.com",
    phone: "555-0100",
    company: "Acme Staffing",
    notes: "Sourced via LinkedIn.",
    opportunity_count: 1,
  };
  const secondaryContact: LinkedContact = {
    id: -2,
    name: "Riley Chen",
    title: "Hiring manager",
    email: "riley@example.com",
    phone: null,
    company: "Acme Corp",
    notes: null,
    opportunity_count: 1,
  };

  const meetingNote: Note = {
    id: -1,
    opportunity_id: id,
    kind: "meeting",
    contact_id: primaryContact.id,
    title: "Intro call",
    body: "Discussed role scope and timeline. Team of 6, greenfield platform work.",
    ai_summary: "Positive intro call; recruiter will schedule a technical screen next week.",
    occurred_at: daysAgoIso(1, 15),
    meeting_type: "zoom",
    attendees: [
      { name: "Jordan Ellis", email: "jordan.ellis@example.com" },
      { name: "Matt Werth", email: "matt@example.com" },
    ],
    transcript: "…(mock transcript would go here)…",
    source: "manual",
    external_id: null,
    source_updated_at: null,
    external_folder_id: null,
    external_folder_name: null,
    web_url: null,
    dismissed_at: null,
    created_at: daysAgoIso(1, 15),
    updated_at: daysAgoIso(1, 15),
  };

  const plainNote: Note = {
    id: -2,
    opportunity_id: id,
    kind: "note",
    contact_id: null,
    title: null,
    body: "Followed up by email to confirm next steps and availability for a screen.",
    ai_summary: null,
    occurred_at: daysAgoIso(2, 9),
    meeting_type: null,
    attendees: null,
    transcript: null,
    source: "manual",
    external_id: null,
    source_updated_at: null,
    external_folder_id: null,
    external_folder_name: null,
    web_url: null,
    dismissed_at: null,
    created_at: daysAgoIso(2, 9),
    updated_at: daysAgoIso(2, 9),
  };

  const email: Email = {
    id: -1,
    opportunity_id: id,
    contact_id: primaryContact.id,
    from_addr: "jordan.ellis@example.com",
    subject: "Next steps",
    body: "Thanks for the call today — sending over the take-home assignment next.",
    notes: null,
    occurred_at: daysAgoIso(3, 11),
    source: "manual",
    external_id: null,
    created_at: daysAgoIso(3, 11),
    thread_id: null,
    from_name: null,
    to_addrs: [],
    snippet: null,
    is_bulk: false,
    triage_status: "assigned",
    match_method: "human",
    body_fetched_at: null,
  };

  const statusChange: StatusChange = {
    id: -1,
    opportunity_id: id,
    from_status: "bookmark",
    to_status: "applied",
    changed_at: daysAgoIso(4, 8),
  };

  const timeline: TimelineEvent[] = [
    {
      type: "meeting",
      id: `meeting:${meetingNote.id}`,
      occurred_at: meetingNote.occurred_at!,
      note: meetingNote,
    },
    {
      type: "note",
      id: `note:${plainNote.id}`,
      occurred_at: plainNote.occurred_at!,
      note: plainNote,
    },
    {
      type: "email",
      id: `email:${email.id}`,
      occurred_at: email.occurred_at!,
      email,
    },
    {
      type: "status_change",
      id: `status_change:${statusChange.id}`,
      occurred_at: statusChange.changed_at,
      status_change: statusChange,
    },
  ];

  return {
    id,
    company_id: 1,
    company: { id: 1, name: "Acme Corp (mock)", url: "https://acme.example.com", blurb: null },
    kind: "pipeline",
    job_title: "Senior Backend Engineer",
    jd_url: "https://acme.example.com/jobs/123",
    jd_text:
      "Full JD text goes here once pasted in — this app owns the JD, not Granola. " +
      "(This is placeholder mock text shown because the opportunities API is not implemented yet.)",
    jd_blurb: "Backend role on the platform team, Python + Postgres, mostly remote.",
    salary: "$180k base + equity",
    location: "Remote (US)",
    work_mode: "remote",
    excitement: 4,
    status: "applied",
    source: "recruiter",
    primary_contact_id: primaryContact.id,
    notes: "Mock opportunity — backend not implemented yet (501s), showing local sample data.",
    created_at: daysAgoIso(5, 8),
    updated_at: daysAgoIso(1, 15),
    contacts: [primaryContact, secondaryContact],
    primary_contact: primaryContact,
    timeline,
  };
}

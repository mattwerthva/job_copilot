// Opportunity detail — the tracker page (PRD §7B).
//
// One request has everything: getOpportunity(id) returns OpportunityDetail
// (fields + contacts + primary_contact + timeline, newest first). Renders
// the timeline by switching on `event.type` (see ActivityTimeline).

import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  assignEmail,
  createContact,
  createEmail,
  createNote,
  deleteOpportunity,
  extractNote,
  getHealth,
  getOpportunity,
  listOpportunities,
  markEmailPersonal,
  queryKeys,
  updateCompany,
  unlinkContact,
  updateContact,
  updateOpportunity,
  type CompanyUpdate,
  type ContactCreate,
  type ContactUpdate,
  type EmailAssign,
  type EmailCreate,
  type NoteCreate,
  type NoteExtractRun,
  type OpportunityUpdate,
  type TimelineEvent,
} from "../lib/api";
import { opportunitySlug } from "../lib/display";
import { ALL_OPPORTUNITIES, assignNotice } from "../lib/mail";
import { PROPOSAL_SKIP_REASON_LABELS } from "../lib/enums";
import DetailHeader from "../components/DetailHeader";
import JdPanel from "../components/JdPanel";
import ContactsPanel from "../components/ContactsPanel";
import ActivityTimeline from "../components/ActivityTimeline";
import ConfirmButton from "../components/ConfirmButton";
import MergeControl from "../components/MergeControl";
import BriefPanel from "../components/BriefPanel";
import ProposalsPanel from "../components/ProposalsPanel";
import SuggestionsPanel from "../components/SuggestionsPanel";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  return error instanceof Error ? error.message : "Something went wrong.";
}

/** One line summarising what an extraction run did — the two funnels kept
 * separate, because collapsing them hides which half of the pipeline worked.
 *
 * A DROP is the evidence check refusing a value the model could not quote from
 * the note; a SKIP is a question that is already settled (rejected before, or
 * already the column's value). Low yield on a late-stage note is the CORRECT
 * answer, not a broken prompt — the facts were stated two conversations
 * earlier — so this line reports both rather than only the count of proposals.
 */
function extractSummary(run: NoteExtractRun): string {
  const parts = [`${run.created.length} proposed`];
  if (run.replaced) parts.push(`${run.replaced} replaced`);
  if (run.skipped.length) {
    const reasons = [...new Set(run.skipped.map((s) => PROPOSAL_SKIP_REASON_LABELS[s.reason]))];
    parts.push(`${run.skipped.length} skipped (${reasons.join(", ")})`);
  }
  if (run.dropped.length) parts.push(`${run.dropped.length} dropped — no evidence in the note`);
  return `${run.model}, prompt v${run.prompt_version} — ${parts.join(" · ")}`;
}

export default function OpportunityDetailPage() {
  const { id } = useParams<{ id: string }>();
  const oppId = Number(id);
  const queryClient = useQueryClient();
  const invalidateDetail = () =>
    queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(oppId) });

  const detailQuery = useQuery({
    queryKey: queryKeys.opportunity(oppId),
    queryFn: () => getOpportunity(oppId),
    enabled: Number.isFinite(oppId),
  });

  const patchMutation = useMutation({
    mutationFn: (body: OpportunityUpdate) => updateOpportunity(oppId, body),
    onSuccess: (_, body) => {
      invalidateDetail();
      if ("status" in body) {
        queryClient.invalidateQueries({ queryKey: ["opportunities"] });
        queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
      }
      if ("company_name" in body) {
        // Repointing may have CREATED an employer, so the typeahead's list is
        // now stale — and the grid shows the company name.
        queryClient.invalidateQueries({ queryKey: queryKeys.companies });
        queryClient.invalidateQueries({ queryKey: ["opportunities"] });
      }
    },
  });

  // Editing the EMPLOYER, not this role: a rename reaches every opportunity at
  // that company, so this invalidates the whole opportunity list rather than
  // just this page. That breadth is the point of the table.
  const patchCompanyMutation = useMutation({
    mutationFn: ({ companyId, body }: { companyId: number; body: CompanyUpdate }) =>
      updateCompany(companyId, body),
    onSuccess: () => {
      invalidateDetail();
      queryClient.invalidateQueries({ queryKey: queryKeys.companies });
      queryClient.invalidateQueries({ queryKey: ["opportunities"] });
    },
  });

  const addContactMutation = useMutation({
    mutationFn: (body: ContactCreate) => createContact(oppId, body),
    onSuccess: () => {
      invalidateDetail();
      queryClient.invalidateQueries({ queryKey: queryKeys.contacts });
    },
  });

  const updateContactMutation = useMutation({
    mutationFn: ({ id: contactId, body }: { id: number; body: ContactUpdate }) =>
      updateContact(contactId, body),
    onSuccess: invalidateDetail,
  });

  const removeContactMutation = useMutation({
    mutationFn: (contactId: number) => unlinkContact(oppId, contactId),
    onSuccess: () => {
      invalidateDetail();
      // The grid shows the primary POC, which this may have cleared.
      queryClient.invalidateQueries({ queryKey: ["opportunities"] });
    },
  });

  const addNoteMutation = useMutation({
    mutationFn: (body: NoteCreate) => createNote(oppId, body),
    onSuccess: invalidateDetail,
  });

  const addEmailMutation = useMutation({
    mutationFn: (body: EmailCreate) => createEmail(oppId, body),
    onSuccess: invalidateDetail,
  });

  // Extraction needs an sk-ant- key. Health is already fetched on app load and
  // on the sync page, so this is a cache read in practice rather than a third
  // request — and it lets the button explain itself instead of 503-ing.
  const healthQuery = useQuery({ queryKey: queryKeys.health, queryFn: getHealth });

  const [lastRun, setLastRun] = useState<string | null>(null);
  const extractMutation = useMutation({
    mutationFn: (noteId: number) => extractNote(noteId),
    onSuccess: (run) => {
      setLastRun(extractSummary(run));
      // The run created proposals; nothing was written to any column, so the
      // opportunity itself is untouched and only the proposal list is stale.
      queryClient.invalidateQueries({ queryKey: queryKeys.proposals(oppId) });
    },
  });

  // Correcting a synced email the rules placed here (ingest I3b). The move
  // target list is the same one the Mail page's picker reads, so it is
  // usually a cache hit.
  const opportunitiesQuery = useQuery({
    queryKey: queryKeys.opportunities(ALL_OPPORTUNITIES),
    queryFn: () => listOpportunities(ALL_OPPORTUNITIES),
  });
  const [emailNotice, setEmailNotice] = useState<string | null>(null);

  // A real delete: notes, emails, contacts links and status history go with
  // it (schema cascades). Synced Gmail rows come back on the next sync and are
  // routed again, since nothing remembers them; Granola notes do not.
  const navigate = useNavigate();
  const deleteMutation = useMutation({
    mutationFn: () => deleteOpportunity(oppId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["opportunities"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
      queryClient.removeQueries({ queryKey: queryKeys.opportunity(oppId) });
      navigate("/");
    },
  });
  const moveEmailMutation = useMutation({
    mutationFn: ({ emailId, body }: { emailId: number; body: EmailAssign }) =>
      assignEmail(emailId, body),
    onSuccess: (result) => {
      setEmailNotice(assignNotice(result));
      // The thread may have moved with it, off this timeline and onto the other.
      queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(oppId) });
      if (result.email.opportunity_id !== null) {
        queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(result.email.opportunity_id) });
      }
      if (result.created_opportunity) {
        queryClient.invalidateQueries({ queryKey: ["opportunities"] });
        queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
        queryClient.invalidateQueries({ queryKey: queryKeys.contacts });
      }
    },
  });
  const personalEmailMutation = useMutation({
    mutationFn: (emailId: number) => markEmailPersonal(emailId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(oppId) }),
  });

  // Every mutation on this page can fail (backend down, 404, validation).
  // Without this, a failed inline edit just reverts to the cached value and
  // reads as a successful save. Same pattern as SyncPage's per-mutation errors.
  const mutationErrors = (
    [
      ["Save", patchMutation] as const,
      ["Add contact", addContactMutation] as const,
      ["Update contact", updateContactMutation] as const,
      ["Remove contact", removeContactMutation] as const,
      ["Add note", addNoteMutation] as const,
      ["Add email", addEmailMutation] as const,
      ["Extract", extractMutation] as const,
      ["Move email", moveEmailMutation] as const,
      ["Mark personal", personalEmailMutation] as const,
      ["Delete", deleteMutation] as const,
    ] as const
  )
    .filter(([, m]) => m.isError)
    .map(([label, m]) => `${label} failed: ${errorMessage(m.error)}`);

  if (!Number.isFinite(oppId)) {
    return <p className="text-red-600">Invalid opportunity id.</p>;
  }

  if (detailQuery.isPending) {
    return <p className="text-sm text-slate-500">Loading…</p>;
  }

  if (detailQuery.isError) {
    return (
      <div className="text-sm text-red-600">
        Failed to load opportunity: {(detailQuery.error as Error).message}
      </div>
    );
  }

  const opportunity = detailQuery.data;

  return (
    <section className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <Link to="/" className="text-sm text-slate-500 hover:underline">
          ← Pipeline
        </Link>
        {/* Read-only label. Company stays editable in DetailHeader and the POC
            in ContactsPanel — this line is composed from both, never edited. */}
        <h1 className="text-xl font-semibold">{opportunitySlug(opportunity)}</h1>
        <div className="flex items-center gap-2">
          {/* Merge keeps the duplicate's notes, mail and proposals; Delete
              cascades them away. Side by side so the choice is visible. */}
          <MergeControl keeperId={opportunity.id} />
          <ConfirmButton
            label="Delete"
            confirmLabel={deleteLabel(opportunity.timeline)}
            title="Delete this opportunity and everything attached (to keep it, merge instead)"
            pending={deleteMutation.isPending}
            onConfirm={() => deleteMutation.mutate()}
          />
        </div>
      </div>

      {emailNotice && (
        <p className="rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{emailNotice}</p>
      )}

      {mutationErrors.length > 0 && (
        <div className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-800">
          {mutationErrors.map((msg) => (
            <p key={msg}>{msg}</p>
          ))}
        </div>
      )}

      <DetailHeader
        opportunity={opportunity}
        onPatch={(body) => patchMutation.mutate(body)}
        onPatchCompany={(companyId, body) => patchCompanyMutation.mutate({ companyId, body })}
      />

      {/* Full width and above the fold: this is a decision queue, and it
          renders nothing at all when there is nothing pending. Putting it in a
          column beside the timeline would cramp the before → after diff and
          bury it under activity on a busy opportunity. */}
      <ProposalsPanel opportunity={opportunity} />

      {/* The agent's other decision queue (Phase E, Commit 2): actions rather
          than field values. Beside proposals for the same reason — work
          waiting on a decision goes above the fold — and, like them, absent
          when there is nothing pending. */}
      <SuggestionsPanel opportunityId={opportunity.id} />

      {/* Below the proposals queue on purpose: proposals are work waiting
          on a decision, the brief is something you ask for. Pending
          decisions should not be pushed under a page of prose. */}
      <BriefPanel opportunity={opportunity} />

      {lastRun && (
        <div className="flex items-start justify-between gap-3 rounded-md border border-violet-200 bg-violet-50 p-2 text-xs text-violet-800">
          <span>{lastRun}</span>
          <button type="button" onClick={() => setLastRun(null)} className="text-violet-500">
            dismiss
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="flex flex-col gap-4 lg:col-span-2">
          <JdPanel
            opportunity={opportunity}
            onPatch={(body) => patchMutation.mutate(body)}
            onUseNote={(noteId) => {
              // The suggestion carries an id; the note's text is already on this
              // page inside the timeline, so accepting one costs no extra request.
              const event = opportunity.timeline.find(
                (e) => (e.type === "note" || e.type === "meeting") && e.note.id === noteId,
              );
              const note = event && "note" in event ? event.note : null;
              const text = note?.body?.trim() || note?.transcript?.trim();
              if (text) patchMutation.mutate({ jd_text: text });
            }}
          />
          <ActivityTimeline
            timeline={opportunity.timeline}
            contacts={opportunity.contacts}
            onAddNote={(body) => addNoteMutation.mutate(body)}
            onAddEmail={(body) => addEmailMutation.mutate(body)}
            onExtractNote={(noteId) => extractMutation.mutate(noteId)}
            extractingNoteId={extractMutation.isPending ? extractMutation.variables : null}
            extractDisabledReason={
              healthQuery.data && !healthQuery.data.anthropic_configured
                ? "Set ANTHROPIC_API_KEY in backend/.env to extract fields"
                : null
            }
            emailActions={{
              opportunities: opportunitiesQuery.data ?? [],
              onMove: (emailId, body) => moveEmailMutation.mutate({ emailId, body }),
              onPersonal: (emailId) => personalEmailMutation.mutate(emailId),
              pendingEmailId: moveEmailMutation.isPending
                ? moveEmailMutation.variables.emailId
                : personalEmailMutation.isPending
                  ? personalEmailMutation.variables
                  : null,
            }}
          />
        </div>
        <ContactsPanel
          contacts={opportunity.contacts}
          primaryContactId={opportunity.primary_contact_id}
          onAddContact={(body) => addContactMutation.mutate(body)}
          onUpdateContact={(id, body) => updateContactMutation.mutate({ id, body })}
          onMakePrimary={(contactId) => patchMutation.mutate({ primary_contact_id: contactId })}
          onRemoveContact={(contactId) => removeContactMutation.mutate(contactId)}
          removingId={removeContactMutation.isPending ? removeContactMutation.variables : null}
        />
      </div>
    </section>
  );
}

/** The armed Delete button says what goes with the opportunity. */
function deleteLabel(timeline: TimelineEvent[]): string {
  const notes = timeline.filter((e) => e.type === "note" || e.type === "meeting").length;
  const emails = timeline.filter((e) => e.type === "email").length;
  if (notes + emails === 0) return "Delete — nothing attached";
  const parts = [notes && `${notes} note${notes === 1 ? "" : "s"}`, emails && `${emails} email${emails === 1 ? "" : "s"}`];
  return `Delete with ${parts.filter(Boolean).join(" and ")}`;
}

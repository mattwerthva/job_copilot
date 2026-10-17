// Field proposals — the human gate (Phase B, Commit 2).
//
// An LLM read a conversation and proposed values for columns that are empty or
// wrong. Nothing was written. This panel is where each one is accepted or
// rejected, ONE FIELD AT A TIME.
//
// Per-field, not per-note, and that is a product decision with teeth: some
// values in one extraction will be right and some wrong: that is the normal
// case. Whole-note approval forces a human to reject four correct fields to
// avoid one bad one, and after a couple of rounds of that they stop reading —
// which is the failure mode that kills a human-in-the-loop feature outright.
//
// ── where "before" comes from ──────────────────────────────────────────────
// From the `opportunity` prop, NOT from `proposal.current_value`. That field is
// an audit snapshot of what the column held when the model was asked; if you
// edit salary by hand afterwards, rendering it would strike through a value
// that is no longer in the field two inches above. The diff and the field
// editor read the same cached object, so they cannot disagree on screen.
//
// ── the panel disappears when there is nothing pending ─────────────────────
// No empty state. Most opportunities have no proposals most of the time, and a
// permanent "nothing here" card is furniture that earns nothing. This is a
// transient work surface: present when there is work, gone when there is not.
//
// OWNER: Phase B — do not edit from other screens.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  acceptProposal,
  listProposals,
  queryKeys,
  rejectProposal,
  type FieldProposal,
  type OpportunityDetail,
} from "../lib/api";
import {
  EXTRACTABLE_FIELD_LABELS,
  OPPORTUNITY_SOURCE_LABELS,
  WORK_MODE_LABELS,
  type ExtractableField,
} from "../lib/enums";
import { ClampedText } from "./CollapsedText";

interface ProposalsPanelProps {
  opportunity: OpportunityDetail;
}

/**
 * The LIVE value of whatever column this proposal targets.
 *
 * An exhaustive switch on purpose: TypeScript narrows `field` to `never` in the
 * default branch, so adding a seventh extractable field to the enum fails the
 * BUILD here rather than silently rendering every proposal for it as a fill.
 * The compiler is doing the job a hand-maintained lookup table would forget.
 */
function liveValue(opportunity: OpportunityDetail, field: ExtractableField): string | null {
  switch (field) {
    case "job_title":
      return opportunity.job_title;
    case "location":
      return opportunity.location;
    case "work_mode":
      return opportunity.work_mode;
    case "salary":
      return opportunity.salary;
    case "source":
      return opportunity.source;
    case "jd_url":
      return opportunity.jd_url;
    case "jd_text":
      return opportunity.jd_text;
    // The one field that is not an `opportunities` column — it belongs to the
    // employer, which is shared by every role at it.
    case "company_blurb":
      return opportunity.company?.blurb ?? null;
    default: {
      const unhandled: never = field;
      return unhandled;
    }
  }
}

/** Render closed-set values the way the rest of the UI does — "Remote", not "remote". */
function display(field: ExtractableField, value: string | null): string | null {
  if (!value) return null;
  if (field === "work_mode") return WORK_MODE_LABELS[value as keyof typeof WORK_MODE_LABELS] ?? value;
  if (field === "source")
    return OPPORTUNITY_SOURCE_LABELS[value as keyof typeof OPPORTUNITY_SOURCE_LABELS] ?? value;
  return value;
}

function noteLabel(proposal: FieldProposal): string {
  const title = proposal.note_title?.trim() || "a synced note";
  // Same row, same gate, whoever filed it — but which one did is worth a word:
  // an agent proposal can be traced to its run on the /agent page.
  const by = proposal.agent_run_id ? ` · by the agent, run ${proposal.agent_run_id}` : "";
  if (!proposal.note_occurred_at) return title + by;
  const when = new Date(proposal.note_occurred_at).toLocaleDateString(undefined, {
    dateStyle: "medium",
  });
  return `${title} · ${when}${by}`;
}

export default function ProposalsPanel({ opportunity }: ProposalsPanelProps) {
  const queryClient = useQueryClient();

  const { data: proposals = [], error } = useQuery({
    queryKey: queryKeys.proposals(opportunity.id),
    queryFn: () => listProposals(opportunity.id),
  });

  /**
   * Accepting writes the column, so the invalidation follows THE WRITE, not the
   * button. A `company_blurb` lands on the employer, which is shared by every
   * role at it — the same blast radius the company rename on this page already
   * reasons about — so it invalidates the company list and the grid too.
   */
  function invalidateFor(proposal: FieldProposal) {
    queryClient.invalidateQueries({ queryKey: queryKeys.proposals(opportunity.id) });
    queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(opportunity.id) });
    if (proposal.target === "company") {
      queryClient.invalidateQueries({ queryKey: queryKeys.companies });
      queryClient.invalidateQueries({ queryKey: ["opportunities"] });
    }
  }

  // DELIBERATELY NOT OPTIMISTIC. Optimistic updates are the normal idiom and
  // they are wrong here: this whole panel exists so a human can trust what is
  // on screen, and showing a value as applied before the server confirms it
  // means a failed accept renders exactly like a successful one. One round trip
  // is a cheap price for the screen never lying.
  const acceptMutation = useMutation({
    mutationFn: (proposal: FieldProposal) => acceptProposal(proposal.id),
    onSuccess: (_data, proposal) => invalidateFor(proposal),
  });

  const rejectMutation = useMutation({
    mutationFn: (proposal: FieldProposal) => rejectProposal(proposal.id),
    // Rejecting writes no column, so only the list changes — but the row it
    // leaves behind is the memory that stops the value being proposed again.
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: queryKeys.proposals(opportunity.id) }),
  });

  if (error) {
    const message = error instanceof ApiError ? error.detail : (error as Error).message;
    return (
      <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800">
        Could not load field proposals: {message}
      </div>
    );
  }

  // The panel is the work, so no work means no panel. See the header comment.
  if (proposals.length === 0) return null;

  const failure = acceptMutation.error ?? rejectMutation.error;

  return (
    <div className="rounded-lg border border-violet-200 bg-violet-50/50 p-4">
      <div className="mb-1 flex items-baseline justify-between">
        <h2 className="text-sm font-semibold text-violet-900">
          Proposed from your conversations
        </h2>
        <span className="text-xs text-violet-700">
          {proposals.length} field{proposals.length === 1 ? "" : "s"} to review
        </span>
      </div>
      <p className="mb-3 text-xs text-violet-700">
        Read out of the notes below by a model. Nothing is saved until you accept it.
      </p>

      {failure && (
        <p className="mb-3 rounded border border-red-300 bg-red-50 p-2 text-sm text-red-800">
          {failure instanceof ApiError ? failure.detail : (failure as Error).message}
        </p>
      )}

      <ul className="flex flex-col gap-2">
        {proposals.map((proposal) => (
          <ProposalRow
            key={proposal.id}
            proposal={proposal}
            current={liveValue(opportunity, proposal.field)}
            // ONE mutation shared by N rows would make `isPending` true for
            // every row while any one is in flight, greying out five buttons
            // when you clicked one. TanStack exposes the in-flight arguments,
            // so comparing against them keeps the busy state on the right row
            // without spawning a mutation per item.
            busy={
              (acceptMutation.isPending && acceptMutation.variables?.id === proposal.id) ||
              (rejectMutation.isPending && rejectMutation.variables?.id === proposal.id)
            }
            onAccept={() => acceptMutation.mutate(proposal)}
            onReject={() => rejectMutation.mutate(proposal)}
          />
        ))}
      </ul>
    </div>
  );
}

function ProposalRow({
  proposal,
  current,
  busy,
  onAccept,
  onReject,
}: {
  proposal: FieldProposal;
  current: string | null;
  busy: boolean;
  onAccept: () => void;
  onReject: () => void;
}) {
  const before = display(proposal.field, current);
  const after = display(proposal.field, proposal.proposed_value);
  const isChange = before !== null;
  // A blurb is a sentence or two; a work mode is one word. Side-by-side reads
  // best for short values and turns into two ragged columns for long ones, so
  // the layout follows the content rather than the field.
  const stacked = (before?.length ?? 0) + after!.length > 70;

  return (
    <li className="rounded-md border border-violet-200 bg-white p-3">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
          {EXTRACTABLE_FIELD_LABELS[proposal.field]}
        </span>
        {/* Same buttons either way — renaming the action would imply two
            different mechanics for one endpoint. The badge states the stakes
            instead, and "replaces" is the one that needs saying: accepting it
            overwrites something a human put there. */}
        <span
          className={`rounded-full px-2 py-0.5 text-[11px] ${
            isChange ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-600"
          }`}
        >
          {isChange ? "replaces" : "fills empty"}
        </span>
      </div>

      {/* THE DIFF. An empty column gets no arrow and no em-dash placeholder:
          "— → Austin, TX" is three glyphs of ceremony around "there was nothing
          here", and it makes a fill look like a change. The arrow has to keep
          meaning something. */}
      <div
        className={`text-sm ${stacked ? "flex flex-col gap-1" : "flex flex-wrap items-baseline gap-2"}`}
      >
        {isChange && (
          <>
            <span className="text-slate-400 line-through">{before}</span>
            <span className="text-slate-400" aria-hidden>
              {stacked ? "↓" : "→"}
            </span>
          </>
        )}
        <span className="font-medium text-slate-900">{after}</span>
      </div>

      {/* The evidence quote, which is this feature's answer to a confidence
          score: it is checkable and a number is not. The backend already
          dropped any proposal whose quote is not in the note, so what is left
          is a span you can read and judge in a second. */}
      <div className="mt-2 border-l-2 border-violet-200 pl-2 text-xs text-slate-600">
        <ClampedText raw={proposal.evidence} lines={3} collapseOver={280}>
          <p className="italic">“{proposal.evidence}”</p>
        </ClampedText>
        <p className="mt-1 text-slate-400">from {noteLabel(proposal)}</p>
      </div>

      <div className="mt-2 flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onAccept}
          className="rounded bg-slate-900 px-2 py-1 text-xs text-white disabled:opacity-50"
        >
          Accept
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onReject}
          className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600 disabled:opacity-50"
          // Rejecting is not "dismiss for now" — the row it writes is what
          // stops this value ever being proposed again, so say so.
          title="Never propose this value for this field from this note again"
        >
          Reject
        </button>
      </div>
    </li>
  );
}

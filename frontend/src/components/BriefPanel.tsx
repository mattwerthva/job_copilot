// The streamed prep brief (Phase C, Commit 2).
//
// An LLM is given everything the tracker knows about ONE opportunity —
// structured facts, the people, the status history, every conversation oldest
// first — plus the user's own background documents, and writes a brief. It is
// read-only: nothing here proposes or writes a value. That is what makes it a
// different shape from ProposalsPanel next door, which is a decision queue.
//
// ── why the text is not in TanStack Query ─────────────────────────────────
// See `lib/useBriefStream.ts`. Short version: a stream has no final value until
// it ends, and what we render is the partial. Query keeps owning the
// opportunity; the tokens live in local state.
//
// ── why the brief is not stored ───────────────────────────────────────────
// Its inputs change. A note lands and yesterday's brief is quietly wrong, and a
// stored brief with no fingerprint of what it was built from is a fact with no
// provenance — in an app whose whole discipline is provenance. Regeneration
// costs about seven cents. Revisit when it needs to be readable without an API
// key, or comparable against an older one.
//
// OWNER: Phase C — do not edit from other screens.

import Markdown from "./Markdown";
import { useBriefStream } from "../lib/useBriefStream";
import type { OpportunityDetail } from "../lib/api";

export default function BriefPanel({ opportunity }: { opportunity: OpportunityDetail }) {
  const brief = useBriefStream(opportunity.id);
  // A conversation is a note OR a meeting: the timeline splits `notes` rows by
  // `kind`, and Granola recordings — almost every row — are meetings. Counting
  // only "note" disabled the brief on 77 of 78 opportunities. `brief.assemble`
  // reads both kinds, so this gate now agrees with what it would send.
  const noteCount = opportunity.timeline.filter(
    (e) => e.type === "note" || e.type === "meeting",
  ).length;

  return (
    <section className="rounded-md border border-slate-200 bg-white p-3">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-800">Prep brief</h2>
          <p className="text-xs text-slate-500">
            Everything on this opportunity, read in one pass against your background.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {brief.status === "streaming" && (
            <button
              type="button"
              onClick={brief.cancel}
              className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600"
            >
              stop
            </button>
          )}
          <button
            type="button"
            onClick={() => void brief.run()}
            disabled={brief.status === "streaming" || noteCount === 0}
            className="rounded bg-slate-800 px-3 py-1 text-xs font-medium text-white disabled:bg-slate-300"
          >
            {brief.status === "idle" ? "Write a brief" : "Rewrite"}
          </button>
        </div>
      </div>

      {noteCount === 0 && brief.status === "idle" && (
        // Not a disabled button with no explanation: with no conversations the
        // brief has nothing to read, and saying so beats generating a page of
        // hedging from the structured columns alone.
        <p className="mt-2 text-xs text-slate-500">
          No conversations attached yet — there is nothing to brief from.
        </p>
      )}

      {/* Reported BEFORE the answer, deliberately. If the oversize guard
          dropped transcripts, that has to be visible while the brief is being
          read, not after it has already been believed. */}
      {brief.start && brief.start.dropped_transcripts.length > 0 && (
        <p className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
          Context budget: the transcripts for {brief.start.dropped_transcripts.length} older
          conversation(s) were omitted. Their summaries are still included.
        </p>
      )}

      {brief.error && (
        <p className="mt-2 rounded border border-rose-300 bg-rose-50 p-2 text-xs text-rose-800">
          {brief.error}
        </p>
      )}

      {(brief.text || brief.status === "streaming") && (
        <div className="mt-3 text-sm text-slate-700">
          <Markdown>{brief.text}</Markdown>
          {brief.status === "streaming" && (
            <span className="ml-0.5 inline-block h-4 w-2 animate-pulse bg-slate-400 align-middle" />
          )}
        </div>
      )}

      {brief.usage && (
        // Measured, not estimated — the `done` frame carries the API's own
        // numbers.
        //
        // `input_tokens` is the UNCACHED REMAINDER, not the prompt size: the
        // total is input + cache_read + cache_creation. Showing the bare field
        // halves the apparent prompt on a cache hit, which is how a working
        // cache gets mistaken for a shrinking context. Measured on a live run:
        // 10,148 "in" against 10,022 served from cache.
        //
        // A cache_read of zero across repeated briefs means the stable prefix
        // is being invalidated — a bug, not a tuning question.
        <p className="mt-3 border-t border-slate-100 pt-2 text-[11px] text-slate-400">
          {(
            (brief.usage.input_tokens ?? 0) +
            (brief.usage.cache_read_input_tokens ?? 0) +
            (brief.usage.cache_creation_input_tokens ?? 0)
          ).toLocaleString()}{" "}
          in · {brief.usage.output_tokens?.toLocaleString()} out
          {brief.usage.cache_read_input_tokens
            ? ` · ${brief.usage.cache_read_input_tokens.toLocaleString()} of that cached`
            : ""}{" "}
          · {brief.usage.model}
        </p>
      )}
    </section>
  );
}

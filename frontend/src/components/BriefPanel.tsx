// The streamed prep brief (Phase C, Commit 2; stored since migration 0013).
//
// An LLM is given everything the tracker knows about ONE opportunity —
// structured facts, the people, the status history, every conversation oldest
// first — plus the user's own background documents, and writes a brief. It is
// read-only: nothing here proposes or writes a value. That is what makes it a
// different shape from ProposalsPanel next door, which is a decision queue.
//
// ── why the text is not in TanStack Query while it streams ────────────────
// See `lib/useBriefStream.ts`. Short version: a stream has no final value until
// it ends, and what we render is the partial. Query owns the STORED briefs —
// those are ordinary request → value data — and the live tokens stay in local
// state.
//
// ── why the brief is stored now, and how it stays honest ──────────────────
// Phase C left it unstored: its inputs change, and a stored brief with no
// record of what it was built from is a fact with no provenance. Each row now
// carries a fingerprint of every note it read, and the server reports what has
// changed since (`changes_since`). So the page opens on the latest brief for
// free, and a brief written before two new conversations SAYS so, in amber,
// above its text. Every Refresh writes a new row; none is overwritten.
//
// OWNER: Phase C — do not edit from other screens.

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import Markdown from "./Markdown";
import { useBriefStream } from "../lib/useBriefStream";
import { listBriefs, queryKeys, type Brief, type BriefChanges, type OpportunityDetail } from "../lib/api";

export default function BriefPanel({ opportunity }: { opportunity: OpportunityDetail }) {
  const brief = useBriefStream(opportunity.id);
  const queryClient = useQueryClient();
  const stored = useQuery({
    queryKey: queryKeys.briefs(opportunity.id),
    queryFn: () => listBriefs(opportunity.id),
  });
  /** An earlier brief picked from the list; null shows the live or latest one. */
  const [picked, setPicked] = useState<number | null>(null);

  // A conversation is a note OR a meeting: the timeline splits `notes` rows by
  // `kind`, and Granola recordings — almost every row — are meetings. Counting
  // only "note" disabled the brief on 77 of 78 opportunities. `brief.assemble`
  // reads both kinds, so this gate now agrees with what it would send.
  const noteCount = opportunity.timeline.filter(
    (e) => e.type === "note" || e.type === "meeting",
  ).length;

  // The row is written when the stream opens and closed before `done` or
  // `error` goes out, so refetching on those transitions always finds it.
  useEffect(() => {
    if (brief.status !== "streaming") {
      void queryClient.invalidateQueries({ queryKey: queryKeys.briefs(opportunity.id) });
    }
  }, [queryClient, opportunity.id, brief.status]);

  const briefs = stored.data ?? [];
  const latest = briefs.find((b) => b.status === "completed") ?? null;
  const pickedBrief = picked === null ? null : (briefs.find((b) => b.id === picked) ?? null);
  // What the body shows: a picked brief, else this visit's stream, else the
  // latest stored one.
  const showLive = pickedBrief === null && brief.status !== "idle";
  const shown = pickedBrief ?? (showLive ? null : latest);

  function rewrite() {
    setPicked(null);
    void brief.run();
  }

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
            onClick={rewrite}
            disabled={brief.status === "streaming" || noteCount === 0}
            className="rounded bg-slate-800 px-3 py-1 text-xs font-medium text-white disabled:bg-slate-300"
          >
            {latest || brief.status !== "idle" ? "Refresh" : "Write a brief"}
          </button>
        </div>
      </div>

      {noteCount === 0 && !latest && brief.status === "idle" && (
        // Not a disabled button with no explanation: with no conversations the
        // brief has nothing to read, and saying so beats generating a page of
        // hedging from the structured columns alone.
        <p className="mt-2 text-xs text-slate-500">
          No conversations attached yet — there is nothing to brief from.
        </p>
      )}

      {showLive && <LiveBrief brief={brief} />}
      {shown && <StoredBrief brief={shown} isLatest={shown.id === latest?.id} />}

      {briefs.length > 1 && (
        <details className="mt-3 border-t border-slate-100 pt-2 text-xs">
          <summary className="cursor-pointer text-slate-500">All briefs ({briefs.length})</summary>
          <ul className="mt-1 space-y-0.5">
            {briefs.map((b) => {
              const selected = shown?.id === b.id;
              return (
                <li key={b.id}>
                  <button
                    type="button"
                    onClick={() => setPicked(b.id === latest?.id ? null : b.id)}
                    className={`flex w-full gap-2 rounded px-1 py-0.5 text-left hover:bg-slate-100 ${
                      selected ? "font-medium text-slate-900" : "text-slate-600"
                    }`}
                  >
                    <span>{new Date(b.created_at).toLocaleString()}</span>
                    {b.status !== "completed" && (
                      <span className="text-rose-700">
                        {b.status}
                        {b.error ? ` — ${b.error}` : ""}
                      </span>
                    )}
                    {b.id === latest?.id && <span className="text-slate-400">latest</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </section>
  );
}

function LiveBrief({ brief }: { brief: ReturnType<typeof useBriefStream> }) {
  return (
    <>
      {/* Reported BEFORE the answer, deliberately. If the oversize guard
          dropped transcripts, that has to be visible while the brief is being
          read, not after it has already been believed. */}
      {brief.start && <DroppedWarning count={brief.start.dropped_transcripts.length} />}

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

      {brief.usage && <UsageLine usage={brief.usage} />}
    </>
  );
}

function StoredBrief({ brief, isLatest }: { brief: Brief; isLatest: boolean }) {
  const changes = describeChanges(brief.changes_since);
  return (
    <>
      <p className="mt-2 text-xs text-slate-500">
        {isLatest ? "Latest brief" : "Earlier brief"} · written{" "}
        {new Date(brief.created_at).toLocaleString()} · from {brief.notes_read} conversation
        {brief.notes_read === 1 ? "" : "s"}
        {brief.emails_read > 0 ? ` and ${brief.emails_read} email(s)` : ""}
      </p>
      {/* Above the text for the same reason as the dropped-transcript warning:
          a stale brief has to say so before it is believed. */}
      {changes && (
        <p className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
          Since this brief was written: {changes}. Refresh to include them.
        </p>
      )}
      {brief.status !== "completed" && (
        <p className="mt-2 rounded border border-rose-300 bg-rose-50 p-2 text-xs text-rose-800">
          This attempt did not finish ({brief.error ?? brief.status}) — the text below is partial.
        </p>
      )}
      <DroppedWarning count={brief.dropped_transcripts.length} />
      <div className="mt-3 text-sm text-slate-700">
        <Markdown>{brief.text}</Markdown>
      </div>
      {brief.model && <UsageLine usage={{ ...brief, model: brief.model }} />}
    </>
  );
}

function DroppedWarning({ count }: { count: number }) {
  if (count === 0) return null;
  return (
    <p className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
      Context budget: the transcripts for {count} older conversation(s) were omitted. Their
      summaries are still included.
    </p>
  );
}

/** "2 new conversations, 1 edited" — or null when nothing has changed. */
function describeChanges(c: BriefChanges): string | null {
  const parts: string[] = [];
  const n = (count: number, one: string, many: string) =>
    count > 0 && parts.push(`${count} ${count === 1 ? one : many}`);
  n(c.notes_added, "new conversation", "new conversations");
  n(c.notes_changed, "conversation edited", "conversations edited");
  n(c.notes_removed, "conversation removed", "conversations removed");
  n(c.emails_added, "new email", "new emails");
  return parts.length ? parts.join(", ") : null;
}

interface Usage {
  model: string;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_input_tokens: number | null;
  cache_creation_input_tokens: number | null;
}

function UsageLine({ usage }: { usage: Usage }) {
  // Measured, not estimated — the API's own numbers, from the `done` frame or
  // the stored row.
  //
  // `input_tokens` is the UNCACHED REMAINDER, not the prompt size: the
  // total is input + cache_read + cache_creation. Showing the bare field
  // halves the apparent prompt on a cache hit, which is how a working
  // cache gets mistaken for a shrinking context. Measured on a live run:
  // 10,148 "in" against 10,022 served from cache.
  //
  // A cache_read of zero across repeated briefs means the stable prefix
  // is being invalidated — a bug, not a tuning question.
  return (
    <p className="mt-3 border-t border-slate-100 pt-2 text-[11px] text-slate-400">
      {(
        (usage.input_tokens ?? 0) +
        (usage.cache_read_input_tokens ?? 0) +
        (usage.cache_creation_input_tokens ?? 0)
      ).toLocaleString()}{" "}
      in · {usage.output_tokens?.toLocaleString()} out
      {usage.cache_read_input_tokens
        ? ` · ${usage.cache_read_input_tokens.toLocaleString()} of that cached`
        : ""}{" "}
      · {usage.model}
    </p>
  );
}

// Job description panel — url, blurb, and the JD text itself.
//
// OWNER: WP2.2 — do not edit from other screens.
//
// Three ways in, in descending order of reliability:
//
//   1. PASTE       — always works, so it is the one that is always visible
//   2. FROM A NOTE — a synced note titled "JD …", offered as a suggestion
//   3. FETCH       — read the URL; works on maybe one board in four
//
// Fetch is a button, not an effect that fires on render. An automatic fetch
// would hit a third-party site every time this page mounts, and would race the
// user's own typing. More importantly it would make the *failure* invisible:
// the thing that goes wrong here is not an error, it is a page of navigation
// links quietly becoming your job description. So the fetched text is shown in
// a preview and saved only when the human says so.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  fetchJd,
  listJdSuggestions,
  queryKeys,
  type JdFetchResult,
  type Opportunity,
  type OpportunityUpdate,
} from "../lib/api";
import DetailInlineField from "./DetailInlineField";
import Markdown from "./Markdown";
import { ClampedText } from "./CollapsedText";

interface JdPanelProps {
  opportunity: Opportunity;
  onPatch: (body: OpportunityUpdate) => void;
  /** Copy a suggested note's text into `jd_text`. */
  onUseNote?: (noteId: number) => void;
}

export default function JdPanel({ opportunity, onPatch, onUseNote }: JdPanelProps) {
  const queryClient = useQueryClient();
  // Read the stored JD as rendered markdown by default; editing is opt-in, so a
  // long description is legible without a click and still one click from edit.
  const [editingText, setEditingText] = useState(false);
  const [preview, setPreview] = useState<JdFetchResult | null>(null);

  const { data: suggestions = [] } = useQuery({
    queryKey: queryKeys.jdSuggestions(opportunity.id),
    queryFn: () => listJdSuggestions(opportunity.id),
    // Only worth asking when there is no JD yet — that is the only moment the
    // answer changes anything.
    enabled: !opportunity.jd_text,
  });

  const fetchMutation = useMutation({
    mutationFn: () => fetchJd(opportunity.id),
    onSuccess: (result) => setPreview(result),
  });

  function acceptPreview() {
    if (!preview?.text) return;
    onPatch({ jd_text: preview.text });
    setPreview(null);
    queryClient.invalidateQueries({ queryKey: queryKeys.jdSuggestions(opportunity.id) });
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="mb-3 text-sm font-semibold text-slate-700">Job description</h2>

      <div className="flex flex-col gap-4">
        <DetailInlineField
          label="JD URL"
          type="url"
          value={opportunity.jd_url}
          placeholder="https://…"
          onSave={(v) => onPatch({ jd_url: v })}
        />

        <DetailInlineField
          label="Blurb"
          type="textarea"
          rows={2}
          value={opportunity.jd_blurb}
          placeholder="Short summary…"
          onSave={(v) => onPatch({ jd_blurb: v })}
        />

        {/* ── ways to fill an empty JD ─────────────────────────────────────── */}
        {!opportunity.jd_text && (
          <div className="rounded border border-dashed border-slate-300 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!opportunity.jd_url || fetchMutation.isPending}
                onClick={() => fetchMutation.mutate()}
                className="rounded bg-slate-800 px-2 py-1 text-xs text-white disabled:cursor-not-allowed disabled:bg-slate-300"
              >
                {fetchMutation.isPending ? "Fetching…" : "Try fetching from the URL"}
              </button>
              <span className="text-xs text-slate-500">
                {opportunity.jd_url
                  ? "Best effort — many boards block this. Pasting always works."
                  : "Add a JD URL first, or just paste the description below."}
              </span>
            </div>

            {suggestions.length > 0 && (
              <div className="mt-3 border-t border-slate-200 pt-2">
                <p className="text-xs font-medium text-slate-600">
                  These synced notes look like they hold the JD:
                </p>
                <ul className="mt-1 space-y-1">
                  {suggestions.map((s) => (
                    <li key={s.note_id}>
                      <button
                        type="button"
                        onClick={() => onUseNote?.(s.note_id)}
                        className="text-xs text-emerald-700 hover:underline"
                      >
                        Use “{s.title ?? `note ${s.note_id}`}” ({s.chars.toLocaleString()} chars)
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        {/* ── the fetch preview: seen before it is trusted ──────────────────── */}
        {preview && (
          <div
            className={`rounded border p-3 text-xs ${
              preview.ok ? "border-emerald-300 bg-emerald-50" : "border-amber-300 bg-amber-50"
            }`}
          >
            {preview.ok ? (
              <>
                <p className="font-medium text-emerald-900">
                  Fetched {preview.chars.toLocaleString()} characters. Does this look like the
                  job description?
                </p>
                {preview.warning && (
                  <p className="mt-1 rounded bg-amber-100 px-2 py-1 text-amber-900">
                    ⚠ {preview.warning}
                  </p>
                )}
                <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-[11px] text-slate-700">
                  {preview.text?.slice(0, 1500)}
                </pre>
                <div className="mt-2 flex gap-2">
                  <button
                    type="button"
                    onClick={acceptPreview}
                    className="rounded bg-emerald-700 px-2 py-1 text-white"
                  >
                    Use this
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreview(null)}
                    className="text-slate-600 hover:underline"
                  >
                    Discard
                  </button>
                </div>
              </>
            ) : (
              <>
                <p className="font-medium text-amber-900">Couldn’t read that page.</p>
                <p className="mt-1 text-amber-800">{preview.error}</p>
                <button
                  type="button"
                  onClick={() => setPreview(null)}
                  className="mt-2 text-slate-600 hover:underline"
                >
                  Dismiss
                </button>
              </>
            )}
          </div>
        )}

        {/* ── the JD itself ────────────────────────────────────────────────── */}
        {editingText || !opportunity.jd_text ? (
          <DetailInlineField
            label="Full JD text"
            type="textarea"
            rows={12}
            value={opportunity.jd_text}
            placeholder="Paste the full job description…"
            onSave={(v) => {
              onPatch({ jd_text: v });
              setEditingText(false);
            }}
          />
        ) : (
          <div className="flex flex-col gap-1 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Full JD text
              </span>
              <button
                type="button"
                onClick={() => setEditingText(true)}
                className="text-xs text-slate-500 hover:underline"
              >
                Edit
              </button>
            </div>
            {/* Pasted JDs are usually markdown-ish (headings, bullets). Rendering
                them through the same component Granola summaries use keeps one
                markdown style in the app rather than two — and the same clamp,
                so "long field" behaves identically wherever it appears. */}
            <div className="rounded border border-slate-200 p-3 text-sm">
              <ClampedText raw={opportunity.jd_text} lines={6}>
                <Markdown>{opportunity.jd_text}</Markdown>
              </ClampedText>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

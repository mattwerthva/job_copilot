// Two ways to keep a long field from swallowing the page. Which one to use
// depends on whether a PREVIEW is useful, and that differs by field:
//
//   <ClampedText>  — shows the first few lines, expands in place. For an AI
//                    summary, where the opening line is often the whole point
//                    and seeing it is what makes a timeline scannable.
//
//   <Disclosure>   — shows nothing but a labelled toggle. For a transcript,
//                    where the first three lines are "Hi — can you hear me?"
//                    and a preview is pure noise.
//
// Both are presentation only. Nothing is fetched on expand: the data is already
// in the page (measured: a detail payload is ~157 KB and arrives in ~105 ms, so
// splitting the endpoint would add a request to solve a problem nobody has).
// This is a LEGIBILITY fix, not a performance one.

import { useState, type ReactNode } from "react";

// Tailwind generates CSS by SCANNING the source for literal class strings, so a
// template like `line-clamp-${lines}` produces a class that never exists — the
// build succeeds and the clamp silently does nothing. Static strings only.
const CLAMP: Record<number, string> = {
  2: "line-clamp-2",
  3: "line-clamp-3",
  4: "line-clamp-4",
  6: "line-clamp-6",
};

/** Collapse to `lines` and offer to expand, when the content is long enough to
 * be worth hiding. Short content renders untouched — a toggle over three lines
 * is more chrome than it saves. */
export function ClampedText({
  children,
  lines = 3,
  collapseOver = 600,
  raw,
}: {
  children: ReactNode;
  lines?: number;
  /** Characters above which collapsing is worth it. */
  collapseOver?: number;
  /** The plain text, used only to decide whether to collapse at all. */
  raw: string;
}) {
  const [open, setOpen] = useState(false);

  if (raw.length <= collapseOver) return <>{children}</>;

  return (
    <div>
      {/* line-clamp truncates visually without touching the DOM, so expanding
          is instant and the text stays selectable and findable. */}
      <div className={open ? "" : (CLAMP[lines] ?? CLAMP[3])}>{children}</div>
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="mt-1 text-xs font-medium text-slate-500 hover:text-slate-800 hover:underline"
      >
        {open ? "Show less" : `Show more (${raw.length.toLocaleString()} characters)`}
      </button>
    </div>
  );
}

/** A labelled, closed-by-default disclosure.
 *
 * Native <details>/<summary> rather than a useState toggle: it is keyboard
 * operable and screen-reader labelled for free, and browsers expand it to reveal
 * a find-in-page hit — which matters a lot for a transcript, since searching one
 * is the main reason to keep it. */
export function Disclosure({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <details className="mt-2 rounded border border-slate-200 bg-white/60">
      <summary className="cursor-pointer select-none px-2 py-1 text-xs font-medium text-slate-500 hover:text-slate-800">
        {label}
      </summary>
      <div className="max-h-96 overflow-auto border-t border-slate-200 px-2 py-2">{children}</div>
    </details>
  );
}

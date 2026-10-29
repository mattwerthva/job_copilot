// A button that asks twice. For actions that cannot be undone: the first click
// arms it and says what will happen, the second does it, and moving away
// disarms it. Inline rather than `window.confirm`, so the consequence is
// written next to the thing it happens to.

import { useState } from "react";

interface ConfirmButtonProps {
  label: string;
  /** What will happen, shown once armed. */
  confirmLabel: string;
  onConfirm: () => void;
  disabled?: boolean;
  pending?: boolean;
  title?: string;
}

export default function ConfirmButton({
  label,
  confirmLabel,
  onConfirm,
  disabled,
  pending,
  title,
}: ConfirmButtonProps) {
  const [armed, setArmed] = useState(false);

  if (pending) {
    return <span className="px-2 py-1 text-xs text-slate-400">Working…</span>;
  }
  if (!armed) {
    return (
      <button
        type="button"
        disabled={disabled}
        title={title}
        onClick={() => setArmed(true)}
        className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-600 hover:bg-slate-100 disabled:opacity-40"
      >
        {label}
      </button>
    );
  }
  return (
    <span className="flex items-center gap-1" onMouseLeave={() => setArmed(false)}>
      <button
        type="button"
        onClick={() => {
          setArmed(false);
          onConfirm();
        }}
        className="rounded-md bg-red-600 px-2 py-1 text-xs font-medium text-white hover:bg-red-700"
      >
        {confirmLabel}
      </button>
      <button
        type="button"
        onClick={() => setArmed(false)}
        className="px-1 py-1 text-xs text-slate-500 hover:text-slate-700"
      >
        Cancel
      </button>
    </span>
  );
}

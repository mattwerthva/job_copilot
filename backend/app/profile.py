"""Show and curate the profile documents, as the model actually sees them.

    uv run python -m app.profile                     # what load_profile() returns
    uv run python -m app.profile --full              # with the rendered text itself
    uv run python -m app.profile dismiss 99 100      # drop notes from the profile

── why this is a CLI and not a page ────────────────────────────────────────
The profile is the `kind='reference'` opportunity's notes — the user's own
resume, skills and projects — and `services.brief.load_profile` puts ALL of it
into the stable prefix of EVERY brief and EVERY chat turn. Nothing in the UI
shows that set, so there was no way to answer "what is the agent reading about
me right now?", and no way to retire a superseded resume once it had synced.

Measured on the live database 2026-11-06, both halves of that mattered: five
reference notes were in the prefix, three of them resume variants last touched
2026-08-18, and the newest resume was two revisions ahead of all of them. The
model had four documents disagreeing about the same person and no way to tell
which was current — and one of the disagreements was career length, where the
short and detailed resumes legitimately differ (20+ vs 30 years).

`--full` prints the rendered text rather than the row, because the row is not
what goes to the model: `_render_notes` interleaves `summary`, `typed_notes`
and `transcript` under per-note headers, and a profile document's content is
usually in `typed_notes` (what was pasted into Granola) while its `transcript`
is a few seconds of incidental audio.

── dismissal is the retirement mechanism, and it is reversible ──────────────
`dismiss_note` sets `dismissed_at`, which every profile and inbox query already
filters on, and `granola.sync` cannot clear it — re-fetching "cannot un-attach
or un-dismiss" by construction, so a dismissal survives every later sync
without needing the Granola note to be edited or deleted.

Undo is `attach_note`, which clears `dismissed_at` on its way to setting the
opportunity. So this is a hide, not a delete: the row, its body and its chunks
all stay, which is why there is no confirmation prompt here. Rewriting the
Granola note to say "see the newer one" would be the alternative and it is
strictly worse — a pointer still occupies the prefix on every call while
carrying no information the newer document does not already have.

Writes go through `services.notes`, never SQL from here. The whole point of
that service layer is that programmatic and human callers share one validated
path; a hand-run UPDATE to fix the agent's view of its own user would be the
first thing to break it.
"""

import argparse
import sys

from app.services import brief as brief_service
from app.services import notes as notes_service


def _show(full: bool) -> int:
    """Print the profile set and what it costs in the prefix."""
    profile = brief_service.load_profile()
    if not profile:
        print("No profile documents.")
        print(
            "\nThe profile is the notes attached to the `kind='reference'` opportunity.\n"
            "Nothing is attached, so every brief and chat turn runs with no\n"
            "background on the candidate."
        )
        return 0

    rendered = brief_service._render_notes(profile)
    print(f"{len(profile)} profile document(s), oldest first — in the prefix of every call:\n")
    print(f"  {'id':>4}  {'title':<44} {'chars':>7}  {'~tokens':>8}  sources")
    print(f"  {'-' * 4}  {'-' * 44} {'-' * 7}  {'-' * 8}  {'-' * 24}")

    for note in profile:
        # Per note, the same three sources `_render_notes` emits — so a document
        # whose content never made it out of Granola is visible as one that has
        # a summary and nothing else.
        parts = [
            (label, len(text))
            for label, text in (
                ("summary", note.summary),
                ("typed", note.typed_notes),
                ("transcript", note.transcript),
            )
            if text
        ]
        chars = sum(n for _, n in parts)
        sources = ", ".join(f"{label} {n:,}" for label, n in parts) or "(empty)"
        when = note.occurred_at.date().isoformat() if note.occurred_at else "date unknown"
        title = f"{note.title} — {when}"
        if len(title) > 44:
            title = title[:41] + "..."
        print(
            f"  {note.id:>4}  {title:<44} {chars:>7,}  "
            f"{int(chars * brief_service.TOKENS_PER_CHAR):>8,}  {sources}"
        )

    total = len(rendered)
    print(
        f"\n  rendered total: {total:,} chars, "
        f"~{int(total * brief_service.TOKENS_PER_CHAR):,} tokens on every brief and chat turn."
    )
    if full:
        print("\n" + "=" * 78)
        print("AS THE MODEL SEES IT")
        print("=" * 78 + "\n")
        print(rendered)
    else:
        print("  `--full` prints the rendered text itself.")
    return 0


def _dismiss(note_ids: list[int]) -> int:
    """Drop notes from the profile. Reversible — see the module docstring."""
    profile_ids = {n.id for n in brief_service.load_profile()}
    failed = False

    for note_id in note_ids:
        # Not in the profile set is worth saying rather than silently doing:
        # the id may be a typo, or already dismissed, and "dismissed a note
        # that was never in the prefix" is not the outcome anyone asked for.
        if note_id not in profile_ids:
            print(f"  note {note_id}: not an active profile document — skipped", file=sys.stderr)
            failed = True
            continue
        note = notes_service.dismiss_note(note_id)
        if note is None:
            print(f"  note {note_id}: not found", file=sys.stderr)
            failed = True
            continue
        print(f"  note {note_id}: dismissed — {note.title}")

    remaining = brief_service.load_profile()
    rendered = len(brief_service._render_notes(remaining)) if remaining else 0
    print(
        f"\n{len(remaining)} profile document(s) remain, {rendered:,} chars "
        f"(~{int(rendered * brief_service.TOKENS_PER_CHAR):,} tokens)."
    )
    print("Undo any of these by re-attaching the note to the reference opportunity.")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.profile",
        description="Show and curate the candidate's profile documents.",
    )
    parser.add_argument(
        "--full", action="store_true", help="print the rendered text as the model sees it"
    )
    sub = parser.add_subparsers(dest="command")
    dismiss = sub.add_parser("dismiss", help="drop notes from the profile (reversible)")
    dismiss.add_argument("note_ids", type=int, nargs="+", metavar="ID")

    args = parser.parse_args(argv)
    if args.command == "dismiss":
        return _dismiss(args.note_ids)
    return _show(args.full)


if __name__ == "__main__":
    raise SystemExit(main())

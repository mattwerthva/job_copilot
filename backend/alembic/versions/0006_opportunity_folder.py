"""opportunities remember which Granola folder they came from

Revision ID: 0006
Revises: 0005
Create Date: 2026-08-22

Every sync, an unassigned note arrives and a human decides which opportunity it
belongs to. Nothing remembered that decision, so the same folder was re-triaged
from scratch every time — and when the answer was forgotten, a second
opportunity got created for a conversation that already had one. Two such
duplicate pairs existed in this database before commit 1: same employer, same
person, same folder, one week apart, each holding half the thread.

`external_folder_id` on the opportunity closes the loop: the human's choice is
recorded once, and the next note from that folder proposes the same home.

── the id, not the name ─────────────────────────────────────────────────────
The folder ID is the identity; the name is a cached label that may change. This
is the same rule migration 0003 applied to notes, and for the same reason: the
renames that happen in practice are exactly the ones name-matching cannot
survive — `tbd - {POC}` becoming a real employer, or a folder gaining a role
segment. Matching on names re-derives the answer every sync and gets it wrong
precisely when something changed.

── one folder per opportunity, and that direction is the lossy one ──────────
A single column holds ONE folder id, so an opportunity that legitimately
receives notes from two folders can only remember one. That is real: one
opportunity here does exactly that, which is why the backfill below records 30
mappings from 31 unambiguous folders.

The consequence is mild and deliberately chosen — the unrecorded folder simply
proposes nothing, and the human uses the picker exactly as before. Under-
proposing is recoverable in one click; mis-proposing sends a note somewhere
wrong. A join table would represent it faithfully and is not worth a table in a
POC for one row; if it happens a third time, that is the signal to add one.

── NOT unique, on purpose ───────────────────────────────────────────────────
A plain index, not a unique one. Folder → opportunity is not one-to-one:
this database has a deliberate catch-all folder whose notes are spread across
three different opportunities, one per role. A unique constraint would model a
tidier world than the one the data lives in, and would fail the first time the
human filed two roles under one folder — which they already have.

So a folder id lookup returns a LIST of candidates, and the sync screen proposes
among them plus "create a new one". Propose, never auto-attach: an exact folder
match is high confidence, but attaching is expensive to undo, and this project
keeps the human on the step that is hard to reverse (PRD §7C).

── backfilled, but only where the data cannot be lying ──────────────────────
The mapping is normally LEARNED from the human's next attach. Doing only that,
though, means every folder already in use proposes nothing until one more note
arrives from it — and the first note after a gap is exactly when the proposal is
worth most.

So this backfills, from a deliberately narrow rule: a folder is recorded ONLY
when every attached note from it sits on the SAME opportunity. Measured here,
that is 31 of 34 folders. The 3 it skips are precisely the untrustworthy ones —
the two duplicate pairs described above, and a deliberate catch-all folder whose
notes are spread across three roles. The hazard of inferring from history is
that it records a past mistake as a decision; where a folder disagrees with
itself, that is the visible signature of exactly such a mistake, so we decline
to guess and let the human choose next time.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE opportunities ADD COLUMN external_folder_id TEXT")
    # Partial: most opportunities never came from a folder, and the only query
    # is "which opportunities belong to this folder id?" — mirrors
    # notes_external_folder_id_idx from 0003.
    op.execute(
        "CREATE INDEX opportunities_external_folder_id_idx "
        "ON opportunities (external_folder_id) WHERE external_folder_id IS NOT NULL"
    )

    # Only folders that agree with themselves — see the module docstring. A
    # folder whose notes are split across several opportunities is either a
    # deliberate catch-all or the fossil of a duplicate row, and neither is a
    # mapping worth recording on the user's behalf.
    op.execute("""
        WITH unambiguous AS (
            SELECT external_folder_id, MIN(opportunity_id) AS opportunity_id
            FROM notes
            WHERE external_folder_id IS NOT NULL
              AND opportunity_id IS NOT NULL
            GROUP BY external_folder_id
            HAVING COUNT(DISTINCT opportunity_id) = 1
        )
        UPDATE opportunities o
           SET external_folder_id = u.external_folder_id
          FROM unambiguous u
         WHERE o.id = u.opportunity_id
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS opportunities_external_folder_id_idx")
    op.execute("ALTER TABLE opportunities DROP COLUMN external_folder_id")

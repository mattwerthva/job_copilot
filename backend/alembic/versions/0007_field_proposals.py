"""field proposals — the human gate between extraction and a write

Revision ID: 0007
Revises: 0006
Create Date: 2026-08-31

Phase B Commit 2 (`requirements/005_phase_b_plan.md`). Commit 1 built a function
that reads a note and returns verified field values; it writes nothing. This is
where those values land: as PROPOSALS a human accepts or rejects, never as
writes.

── the rejected row IS the memory ───────────────────────────────────────────
There is no second table of refused values. The insert path queries this one:
before creating a proposal it asks whether a `rejected` row already exists for
the same `(note_id, field, value_key)`, and if so creates nothing.

A separate `rejected_values` table would duplicate data this table already
holds, and the two would drift the first time anyone deleted from one.

That puts a live obligation on Commit 3, so it is written here as well as
there: clearing a bad batch is

    DELETE FROM field_proposals WHERE prompt_version = N AND status = 'pending';

Run without that second predicate it deletes the human's decisions, and every
rejected value comes straight back on the next pass. Decided rows are not part
of the model's batch.

── value_key, and why the raw string cannot be the key ──────────────────────
Reject `work_mode = "remote"`; next prompt version the model returns "Remote".
Keyed on the raw string that sails through and the same settled question is
asked again — which is rule 1's failure mode arriving through a capitalisation.

`value_key` is `services.extract.normalise(proposed_value)` — whitespace
collapsed, case folded — computed in Python at insert time and stored, so the
suppression query is a plain equality and can carry a real index. The same
function already normalises evidence for the Commit 1 verification check, so
there is ONE definition of "the same string", not one per call site.

The cost, named because it is real: `value_key` is derived, so changing the
normalisation rule needs a backfill migration. That is a rare deliberate act,
and this project already does migrations.

── two keys, because they do two different jobs ─────────────────────────────
UNIQUENESS is `(note_id, field) WHERE status = 'pending'`. One note states a
field once; two competing pending rows for the same field would make per-field
approval incoherent, which is the same argument `DropReason.DUPLICATE_FIELD`
already makes one layer up.

Kept per-NOTE rather than per-opportunity on purpose. Collapsing pending
proposals across the notes of one opportunity is SUPERSESSION, and supersession
is exactly what `strategy.md` §7 parks for Phase C ("later statements
winning" needs the assemble-an-opportunity's-history machinery the prep brief
needs). Per-note data with per-opportunity uniqueness would be half-building
the parked feature and calling it an index.

SUPPRESSION is `(note_id, field, value_key) WHERE status = 'rejected'` — the
same note scope, matching `005_phase_b_plan.md`'s rule 1 as written.

── target / target_id, and the one field that is not an opportunity column ──
Five of the six extractable fields are `opportunities` columns. `company_blurb`
is `companies.blurb`, so a proposal has to record which table it means.

`target_id` is RESOLVED AND STORED when the proposal is created, not
re-derived at accept time. If the opportunity is repointed at a different
employer in between, the blurb still lands on the company the conversation was
actually about — and a stored id makes the foreign key real rather than
notional. There is no FK constraint on `target_id` itself because it points at
one of two tables; `opportunity_id` carries the cascade, and the blurb case is
guarded in the service (see the ON DELETE note below).

── current_value is an audit snapshot, NOT the diff the UI renders ──────────
It records what the column said at the moment the model was asked. The review
panel's "before" comes live from the opportunity payload the detail page
already holds, so the diff can never disagree with the field editor two inches
above it. This column exists so that a proposal which looks strange three weeks
later can say what it was proposed against.

── notes.extracted_at / extraction_version ──────────────────────────────────
"What still needs processing?" becomes a query instead of a guess. Versioned on
the PROMPT, not on the note: notes are effectively immutable once synced and
prompts are what iterate, so the gate has to be able to see our own pipeline
change. Same lesson as Granola's `force_refresh` — a gate that cannot see its
own side of the comparison is not a gate.
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS field_proposals (
            id              SERIAL PRIMARY KEY,

            -- the conversation the value was read from. CASCADE: a deleted note
            -- takes its proposals with it, including its rejections — there is
            -- nothing left to re-propose them from.
            note_id         INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            -- where the proposal is REVIEWED (the detail page it appears on).
            -- NOT NULL: an unattached inbox note has nowhere to write and never
            -- gets a proposal at all (ProposalSkipReason.NO_TARGET).
            opportunity_id  INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,

            -- what an accept WRITES: 'opportunity' -> opportunities.id,
            -- 'company' -> companies.id. See enums.FIELD_TARGETS.
            target          TEXT    NOT NULL,
            target_id       INTEGER NOT NULL,
            field           TEXT    NOT NULL,   -- enum ExtractableField

            current_value   TEXT,               -- audit snapshot; see the docstring
            proposed_value  TEXT    NOT NULL,
            value_key       TEXT    NOT NULL,   -- normalised proposed_value
            evidence        TEXT    NOT NULL,   -- the verbatim span; never empty

            status          TEXT    NOT NULL DEFAULT 'pending',  -- enum ProposalStatus
            -- Not bookkeeping: these are what make a bad prompt revision
            -- auditable after the fact ("every wrong salary came from v2") and
            -- what turns clearing a bad batch into one DELETE.
            model           TEXT    NOT NULL,
            prompt_version  INTEGER NOT NULL,

            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            decided_at      TIMESTAMPTZ
        )
    """)

    # One pending proposal per (note, field) — see the docstring for why this is
    # note-scoped and not opportunity-scoped.
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS field_proposals_one_pending_idx
            ON field_proposals (note_id, field)
            WHERE status = 'pending'
    """)

    # THE MEMORY. Every insert consults this index; it is the reason a rejected
    # value is never offered twice.
    op.execute("""
        CREATE INDEX IF NOT EXISTS field_proposals_memory_idx
            ON field_proposals (note_id, field, value_key)
            WHERE status = 'rejected'
    """)

    # The review panel's query: this opportunity's pending proposals.
    op.execute("""
        CREATE INDEX IF NOT EXISTS field_proposals_opportunity_idx
            ON field_proposals (opportunity_id, status)
    """)

    # Commit 3's audit query: everything a given prompt revision produced.
    op.execute("""
        CREATE INDEX IF NOT EXISTS field_proposals_prompt_version_idx
            ON field_proposals (prompt_version, status)
    """)

    # Processing state. NULL extracted_at = never processed; a version below
    # settings.extraction_prompt_version = processed by an older prompt.
    op.execute("""
        ALTER TABLE notes
            ADD COLUMN IF NOT EXISTS extracted_at       TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS extraction_version INTEGER
    """)

    # "What still needs processing?" — the whole point of the two columns above.
    op.execute("""
        CREATE INDEX IF NOT EXISTS notes_extraction_version_idx
            ON notes (extraction_version)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS notes_extraction_version_idx")
    op.execute("ALTER TABLE notes DROP COLUMN IF EXISTS extraction_version")
    op.execute("ALTER TABLE notes DROP COLUMN IF EXISTS extracted_at")
    op.execute("DROP TABLE IF EXISTS field_proposals")

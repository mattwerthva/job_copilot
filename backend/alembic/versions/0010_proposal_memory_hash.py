"""index the rejection memory on a hash of value_key

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-06

Phase E Commit 0a (`requirements/012_phase_e_plan.md`). `jd_text` became an
extractable field, and it is the first one whose value is kilobytes.

── the failure ───────────────────────────────────────────────────────────────
`field_proposals_memory_idx` (0007) is a btree on `(note_id, field, value_key)`,
partial on `status = 'rejected'`. A btree entry has a ceiling of ~2.7 KB after
compression. A pending `jd_text` row is outside the partial index, so the
INSERT succeeds; REJECTING it moves the row into the index and the UPDATE fails:

    index row size 3984 exceeds btree version 4 maximum 2704

So the field could be proposed and accepted but not refused — and refusal is the
memory the whole gate depends on (`ProposalStatus`).

── the fix, and why not the alternatives ─────────────────────────────────────
Index `md5(value_key)` instead of the value. The lookup in
`proposals._is_rejected` compares BOTH the hash (which the index serves) and the
raw value (which makes a collision harmless), so the memory's semantics do not
change. md5 is a fixed 32 characters, not a security boundary here.

Rejected: capping `jd_text` length. That keeps the old index by discarding
exactly the values the field exists to hold. A hash index costs no behaviour.

Not touched: `field_proposals_one_pending_idx` is on `(note_id, field)`, with no
value in it, so it has no size problem.

`downgrade` restores the 0007 index, and FAILS if a long value has since been
rejected — correctly, since the old index cannot hold that row.
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS field_proposals_memory_idx")
    op.execute("""
        CREATE INDEX field_proposals_memory_idx
            ON field_proposals (note_id, field, md5(value_key))
            WHERE status = 'rejected'
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS field_proposals_memory_idx")
    op.execute("""
        CREATE INDEX field_proposals_memory_idx
            ON field_proposals (note_id, field, value_key)
            WHERE status = 'rejected'
    """)

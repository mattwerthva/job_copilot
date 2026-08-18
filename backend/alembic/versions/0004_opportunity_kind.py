"""opportunities gain a kind discriminator (pipeline | reference)

Revision ID: 0004
Revises: 0003
Create Date: 2026-08-18

The user's own material — resume variants, a skills-and-gaps document,
tech-project talking points — now arrives through the same Granola ingest path
as everything else, filed under a dedicated folder. That gave it a home: an
opportunity row with those notes attached.

The machinery fits (it wants notes on a timeline); the semantics do not. It is
not a role, it has no pipeline stage, and it would otherwise be counted in the
funnel and ranked as a live job by the first feature that reasons over "my
opportunities".

`kind` separates the two without a second table, mirroring `notes.kind`
(PRD §2.5). `status` on a REFERENCE row is simply unused, exactly as the
meeting-only columns are unused when `notes.kind = 'note'`.

Chosen over adding a `background_data` *status*, which would have needed no
migration at all. Status answers "how far along is this?" — a question that is
meaningless for a resume. Overloading it leaves every future reader of `status`
needing to remember that one value isn't really a status, and reference rows
would still be returned by "list all opportunities" and still counted in the
funnel's other bucket.

NOT NULL DEFAULT 'pipeline' so existing rows are correct with no backfill pass,
and so a writer that forgets the column gets the safe value.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE opportunities ADD COLUMN kind TEXT NOT NULL DEFAULT 'pipeline'")
    # The grid and funnel filter on this on every request. Reference rows are a
    # tiny minority, so a partial index stays small and still serves the lookup.
    op.execute(
        "CREATE INDEX opportunities_kind_idx ON opportunities (kind) WHERE kind <> 'pipeline'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS opportunities_kind_idx")
    op.execute("ALTER TABLE opportunities DROP COLUMN kind")

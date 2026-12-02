"""rename the pre-interview stages: applying → applied, applied → screening

Revision ID: 0014
Revises: 0013
Create Date: 2026-10-15

Phase E Commit 0d (`requirements/012_phase_e_plan.md`). Status words are prompt
text in an agent app, and `applying` reads as "still drafting" when it means the
application has been sent. Lands before Commit 3, whose quiet rule is per stage.

| meaning                              | before     | after       |
|--------------------------------------|------------|-------------|
| submitted, no human contact          | `applying` | `applied`   |
| human contact, awaiting interview    | `applied`  | `screening` |

── the order is the whole migration ─────────────────────────────────────────
`applied → screening` FIRST, then `applying → applied`. The other order turns
both groups into `screening` in its second step, and nothing in the database
can tell them apart again. Downgrade runs the mirror image for the same reason.
Both steps run in one transaction (Alembic's transactional DDL), so a failure
leaves neither half applied.

A database that already holds `screening` rows is refused rather than merged:
those rows would be indistinguishable from the renamed ones.

── what is rewritten ────────────────────────────────────────────────────────
`opportunities.status` and `status_changes.from_status` / `to_status`, so the
audit trail reads in today's words. Text that merely MENTIONS a status — chat
messages, agent run answers, stored briefs — is history and is left as written.
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> None:
    op.execute(f"UPDATE opportunities SET status = '{new}' WHERE status = '{old}'")
    op.execute(f"UPDATE status_changes SET from_status = '{new}' WHERE from_status = '{old}'")
    op.execute(f"UPDATE status_changes SET to_status = '{new}' WHERE to_status = '{old}'")


def _refuse_if_present(status: str) -> None:
    op.execute(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM opportunities WHERE status = '{status}')
               OR EXISTS (SELECT 1 FROM status_changes
                          WHERE from_status = '{status}' OR to_status = '{status}') THEN
                RAISE EXCEPTION 'rows already use status %, refusing to merge them', '{status}';
            END IF;
        END $$
    """)


def upgrade() -> None:
    _refuse_if_present("screening")
    _rename("applied", "screening")
    _rename("applying", "applied")


def downgrade() -> None:
    _refuse_if_present("applying")
    _rename("applied", "applying")
    _rename("screening", "applied")

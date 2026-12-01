"""delete stored Gmail drafts

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-30

027 S2 (`requirements/027_draft_send.md`, `026_sweep_and_status_brief.md`
§ Found: run 13). The ledger's direction rule is "`SENT` = outbound,
otherwise inbound", and an unsent draft carries `DRAFT` alone, so a stored
draft reads as the employer replying and moves `ball_in_court` to us. The
sync now skips drafts (`gmail_sync.is_draft`); this deletes the ones already
stored. A sent draft is its own message, with its own row, so no mail is
lost.

── a person's placement must survive ────────────────────────────────────────
A draft a person attached (`assigned`) may be the only hand-placed row in its
thread. The sync's routing treats that row as the thread's anchor, and its
siblings are attached through it (`match_method = 'thread'`). Deleting the
draft alone would let the next sync detach them. So first, in such a thread,
the rows already on the draft's opportunity take over the placement:
`assigned` / `human`, which is what the person's assign said about the thread.

Deleting a row cascades to its `fetch_email_body` tasks.

Downgrade does nothing: a deleted draft cannot be restored, and the sync
would not store it again.
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

#: A draft that was never sent. Gmail keeps `DRAFT` off the sent copy, but
#: the second condition makes the intent plain.
DRAFT = "'DRAFT' = ANY(labels) AND NOT ('SENT' = ANY(labels))"


def upgrade() -> None:
    op.execute(
        f"""
        UPDATE emails sib
        SET triage_status = 'assigned', match_method = 'human', triaged_at = now()
        FROM emails d
        WHERE d.source = 'gmail' AND d.triage_status = 'assigned'
          AND {DRAFT.replace("labels", "d.labels")}
          AND sib.source = 'gmail' AND sib.thread_id = d.thread_id AND sib.id <> d.id
          AND sib.triage_status = 'matched'
          AND sib.opportunity_id = d.opportunity_id
          AND NOT ({DRAFT.replace("labels", "sib.labels")})
          AND NOT EXISTS (
            SELECT 1 FROM emails o
            WHERE o.source = 'gmail' AND o.thread_id = d.thread_id
              AND o.triage_status = 'assigned'
              AND NOT ({DRAFT.replace("labels", "o.labels")})
          )
        """
    )
    op.execute(f"DELETE FROM emails WHERE source = 'gmail' AND {DRAFT}")


def downgrade() -> None:
    pass

"""emails grow a triage lifecycle; tasks grow a second subject — Gmail sync

Revision ID: 0016
Revises: 0015
Create Date: 2026-10-22

Ingest I3 (`requirements/016_email_calendar_plan.md` D2, D3, D5).

── emails: thin records, then a body after a match ──────────────────────────
A synced message is first stored THIN: the headers matching and threading
need, plus Gmail's snippet. `body` stays NULL until the message is attached to
an opportunity (`fetch_email_body` task, `body_fetched_at`). `to_addrs` holds
To and Cc as Gmail sent them; `message_id_header` and `references_header` are
what a reply needs to land in the conversation (plan §5), captured now because
getting them later means re-reading every message.

`triage_status` is the lifecycle (enum TriageStatus):

    matched   — the rules attached it          (opportunity_id set)
    unrouted  — admitted, the rules can't say  (opportunity_id NULL, triage list)
    assigned  — a person attached it           (opportunity_id set)
    personal  — a person said not job mail     (tombstone)
    filtered  — the rules said not worth a row (tombstone)

A TOMBSTONE keeps only `source`, `external_id` and the status: every field
that says anything about the message is erased. It exists so the next sync
skips that Gmail id instead of fetching it again. Deleting the row would let
the sync recreate it.

The CHECK makes "attached" and "has an opportunity" one fact: a row with an
opportunity is matched or assigned, and a row without one is not. So no
writer, the sync or a PATCH, can leave the two disagreeing.

Existing rows are manual, so a person placed them: `assigned` (or `unrouted`
if one was logged with no opportunity), `match_method = 'human'`.

── tasks: a subject may be an email, or nothing ─────────────────────────────
Until now every task was about a note. `fetch_email_body` is about an email,
and `sync_gmail` is about no row at all (one sync of one mailbox). So
`email_id` joins `note_id`, and the one-live-task index becomes
`(kind, note_id, email_id) NULLS NOT DISTINCT`. With NULLS NOT DISTINCT
(Postgres 15+) two NULLs collide, so the same index gives one live task per
note, one per email, and ONE live task per subject-less kind. Without it, two
derives racing would each insert a live `sync_gmail`: NULL is distinct from
NULL in an ordinary unique index.

── sync_state, ignored_senders ──────────────────────────────────────────────
`sync_state` already holds one row per source (Granola's `last_synced_at`
cursor, baseline). Gmail needs no cursor (`services/gmail_sync.py` says why),
so it adds what a worker-run sync needs instead: `last_started_at` drives when
a sync is owed, and the rest is what the triage page shows. `ignored_senders`: addresses a person
said never to admit, checked by the sync before anything is stored.
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE emails
            ADD COLUMN thread_id          TEXT,
            ADD COLUMN message_id_header  TEXT,
            ADD COLUMN references_header  TEXT,
            ADD COLUMN from_name          TEXT,
            ADD COLUMN to_addrs           TEXT[]  NOT NULL DEFAULT '{}',
            ADD COLUMN snippet            TEXT,
            ADD COLUMN labels             TEXT[]  NOT NULL DEFAULT '{}',
            ADD COLUMN is_bulk            BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN triage_status      TEXT    NOT NULL DEFAULT 'assigned', -- enum TriageStatus
            ADD COLUMN match_method       TEXT,                                -- enum MatchMethod
            ADD COLUMN triaged_at         TIMESTAMPTZ,
            ADD COLUMN body_fetched_at    TIMESTAMPTZ
    """)
    op.execute("""
        UPDATE emails
        SET triage_status = CASE WHEN opportunity_id IS NULL THEN 'unrouted' ELSE 'assigned' END,
            match_method  = CASE WHEN opportunity_id IS NULL THEN NULL ELSE 'human' END
    """)
    op.execute("""
        ALTER TABLE emails ADD CONSTRAINT emails_attached_iff_opportunity
            CHECK ((opportunity_id IS NOT NULL) = (triage_status IN ('matched', 'assigned')))
    """)
    op.execute("CREATE INDEX emails_thread_idx ON emails (thread_id) WHERE thread_id IS NOT NULL")
    op.execute(
        "CREATE INDEX emails_unrouted_idx ON emails (occurred_at) WHERE triage_status = 'unrouted'"
    )

    op.execute("""
        ALTER TABLE tasks
            ADD COLUMN email_id INTEGER REFERENCES emails(id) ON DELETE CASCADE
    """)
    op.execute("DROP INDEX tasks_one_live_per_note_idx")
    op.execute("""
        CREATE UNIQUE INDEX tasks_one_live_idx
            ON tasks (kind, note_id, email_id) NULLS NOT DISTINCT
            WHERE status IN ('pending', 'running')
    """)
    op.execute("CREATE INDEX tasks_email_idx ON tasks (email_id, kind) WHERE email_id IS NOT NULL")

    op.execute("""
        ALTER TABLE sync_state
            ADD COLUMN last_started_at  TIMESTAMPTZ,
            ADD COLUMN last_success_at  TIMESTAMPTZ,
            ADD COLUMN last_error       TEXT,
            ADD COLUMN last_summary     JSONB NOT NULL DEFAULT '{}'
    """)
    op.execute("""
        CREATE TABLE ignored_senders (
            address     TEXT PRIMARY KEY,        -- lower-cased
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ignored_senders")
    op.execute("DELETE FROM sync_state WHERE source = 'gmail'")
    op.execute("""
        ALTER TABLE sync_state
            DROP COLUMN last_started_at, DROP COLUMN last_success_at,
            DROP COLUMN last_error, DROP COLUMN last_summary
    """)
    op.execute("DROP INDEX IF EXISTS tasks_email_idx")
    op.execute("DROP INDEX IF EXISTS tasks_one_live_idx")
    op.execute("DELETE FROM tasks WHERE kind IN ('sync_gmail', 'fetch_email_body')")
    op.execute("""
        CREATE UNIQUE INDEX tasks_one_live_per_note_idx
            ON tasks (kind, note_id)
            WHERE status IN ('pending', 'running')
    """)
    op.execute("ALTER TABLE tasks DROP COLUMN IF EXISTS email_id")
    op.execute("ALTER TABLE emails DROP CONSTRAINT IF EXISTS emails_attached_iff_opportunity")
    op.execute("DROP INDEX IF EXISTS emails_unrouted_idx")
    op.execute("DROP INDEX IF EXISTS emails_thread_idx")
    op.execute("DELETE FROM emails WHERE source = 'gmail'")
    op.execute("""
        ALTER TABLE emails
            DROP COLUMN thread_id, DROP COLUMN message_id_header, DROP COLUMN references_header,
            DROP COLUMN from_name, DROP COLUMN to_addrs, DROP COLUMN snippet, DROP COLUMN labels,
            DROP COLUMN is_bulk, DROP COLUMN triage_status, DROP COLUMN match_method,
            DROP COLUMN triaged_at, DROP COLUMN body_fetched_at
    """)

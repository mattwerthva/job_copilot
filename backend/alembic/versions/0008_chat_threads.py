"""chat threads and messages — asking questions of the corpus

Revision ID: 0008
Revises: 0007
Create Date: 2026-09-02

Phase C Commit 3 (`requirements/007_phase_c_plan.md`). Commit 2 streams a brief
about ONE opportunity; this is the same mechanism at a different scope, plus
multi-turn.

── scope is two id arrays, not a two-valued enum ────────────────────────────
The first draft of this table had `scope ('global' | 'opportunity')` plus a
nullable `opportunity_id`. That cannot express "these three roles" or "this one
conversation", both of which are things a person actually asks about. Two arrays
can, and empty-on-both means the whole corpus.

THE TWO ARRAYS ARE A UNION, NOT AN INTERSECTION. "This opportunity, plus that
unattached note" is the natural reading; the intersection reading would return
almost nothing and would do it silently.

What scope buys, in ascending order of how much it matters:

  1. RETRIEVAL PRE-FILTER. Commit 6's vector search takes the same arrays and
     narrows the candidate set before the search runs, so a scoped question's
     top-k comes from the right place by construction rather than by similarity
     being lucky.
  2. EVALUATION. The harness's arms become one field apart rather than three
     code paths: stuff-everything is the empty scope, stuff-this-scope is a
     populated one, retrieve-within-scope hands the same arrays to the
     retriever. Fewer code paths inside the measuring instrument is worth more
     than it sounds.
  3. CACHING, which is the real reason. A cached prefix is a PREFIX MATCH: it
     survives only while the bytes ahead of the breakpoint are identical.
     Recording scope on the thread is what makes that prefix stable for the
     thread's lifetime. A conversation that silently widened its own context as
     it wandered would rebuild the prefix every turn and never read the cache
     once — paying the 1.25x write premium on every question and never the 0.1x
     read. Fixing scope at creation turns caching from a hopeful annotation into
     a property.

── arrays rather than a join table, and the reason is the ordering ──────────
A `chat_thread_scope` join table would give foreign-key integrity, which is the
usual argument and is normally the right one — migration 0002 did exactly that
for contacts. It loses here because the prefix must be BYTE-IDENTICAL between
turns, so the scope needs a deterministic order. An array preserves insertion
order for free; a join table needs an explicit ordinal column to be
deterministic at all, and a SELECT without ORDER BY that happens to be stable
today is a cache that breaks after a vacuum.

The integrity given up is small and partly desirable: a scope naming a
since-deleted opportunity is a true record of what was asked. Ids are resolved
at send time and anything missing is skipped and reported.

── why the token columns are on every message ───────────────────────────────
Not bookkeeping. They make the item-4-vs-item-6 comparison a GROUP BY rather
than a scraped terminal log. Phase B learned this the expensive way in Commit 3:
information that is not persisted has to be recovered by re-downloading a batch,
and a summary line that does not name its field cannot distinguish opposite
diagnoses.

`cache_read_tokens` in particular is the falsifiable half of the caching claim.
Zero across the turns of one thread means the prefix is being invalidated, which
is a bug rather than a tuning question — and it is a query, not a hunch.
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE chat_threads (
            id                     SERIAL PRIMARY KEY,
            title                  TEXT,
            -- Empty on both = the whole corpus. A union, never an intersection.
            scope_opportunity_ids  INTEGER[] NOT NULL DEFAULT '{}',
            scope_note_ids         INTEGER[] NOT NULL DEFAULT '{}',
            created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at             TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)

    op.execute("""
        CREATE TABLE chat_messages (
            id                     SERIAL PRIMARY KEY,
            thread_id              INTEGER NOT NULL
                                   REFERENCES chat_threads(id) ON DELETE CASCADE,
            role                   TEXT NOT NULL,
            content                TEXT NOT NULL,
            -- Which model and which prompt produced this, so a bad revision is
            -- auditable after the fact. Same reasoning as field_proposals.
            model                  TEXT,
            prompt_version         INTEGER,
            -- input_tokens is the UNCACHED REMAINDER, not the prompt size: the
            -- total is input + cache_read + cache_creation. Storing all three
            -- separately because summing them at read time is possible and
            -- un-summing them is not.
            input_tokens           INTEGER,
            output_tokens          INTEGER,
            cache_read_tokens      INTEGER,
            cache_creation_tokens  INTEGER,
            created_at             TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)

    op.execute("""
        CREATE INDEX chat_messages_thread_id_idx
            ON chat_messages (thread_id, id)
    """)

    op.execute("""
        CREATE TRIGGER chat_threads_set_updated_at
            BEFORE UPDATE ON chat_threads
            FOR EACH ROW EXECUTE FUNCTION set_updated_at()
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS chat_messages")
    op.execute("DROP TABLE IF EXISTS chat_threads")

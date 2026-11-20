---
name: corpus-stats
description: Snapshot the size and health of the job_copilot corpus — opportunities, notes, emails, chunks and embeddings, proposals, worker queue — and write it to a dated file outside the repo. Use when asked for "DB stats", "corpus status", "how big is the corpus", "how many notes/emails/opportunities do we have", or for a before/after reading around an ingest or backfill.
---

# Corpus stats

Read-only. Every query runs against the live `job_copilot` dev database and
writes nothing to it, so this is safe at any time — including mid-ingest.

## Preconditions

```bash
docker compose -p job_copilot up -d        # Postgres must be accepting connections
```

## Collect

The query set is bundled, not improvised — a hand-typed `UNION` of table names
goes stale the moment a migration adds a table, and goes stale *silently*.
`queries.sql` enumerates `pg_class` instead, so a new table appears on its own.

```bash
FLOOR=$(sed -nE 's/^MIN_TRANSCRIPT_CHARS *= *([0-9_]+).*/\1/p' \
          backend/app/services/chunking.py | tr -d _)
docker exec -i job_copilot_pg psql -U dev -d job_copilot \
  -v floor="$FLOOR" -f - < .claude/skills/corpus-stats/queries.sql
```

Read `MIN_TRANSCRIPT_CHARS` from the source every run; don't hardcode it. §5 of
the output is a *reconciliation* against that constant, and a stale value makes
it assert something false. (Match the whole assignment as above — a bare
`grep -oE '[0-9_]+'` also matches the underscores inside the constant's name and
yields a multi-line value.)

## Where the file goes — outside this repo

```bash
DIR="../../job_copilot_learning/corpus_stats"
mkdir -p "$DIR"
OUT="$DIR/corpus_status_$(date +%Y_%m_%d).md"
```

That is `corpus_stats/` inside the sibling `job_copilot_learning/` folder in the
parent workspace, **which has no remote**. The subfolder keeps generated census
output from crowding the hand-written notes beside it, and `mkdir -p` means a
machine that has never run this does not fail on a missing directory.

Writing outside the repo is not a filing preference. These numbers are a census
of a real job search: how many employers went to `not_selected`, how many are
`interviewing` right now. Aggregate counts of real pipeline state belong with
the private material, not in a repo that is shared — the same boundary the root
`CLAUDE.md` draws for names and companies.

Never write the snapshot inside this repo, not even to a gitignored path.

One file per day, named for the day. **Never edit an existing snapshot to
refresh its numbers** — the point of dating them is that two files can be
compared, and a retroactively updated file silently destroys the comparison.
Same rule the README's measurement table follows: one dated run, not a live
counter.

## Report

Write the sections in the order the SQL emits them, as prose and small tables,
not as pasted `psql` output. Lead with the headline counts (opportunities,
notes, emails, chunks). Then:

- **Reconcile, don't just report.** `notes.embedded_at` is set on far more notes
  than appear in `chunks.note_id`, and that gap is *expected*: transcripts under
  `MIN_TRANSCRIPT_CHARS` are skipped as test recordings and abandoned calls.
  Say so, and give §5's `above_floor` — the count the rule does **not** explain.
  `above_floor > 0` is the only part of the embedding picture worth chasing.
- **More than one row in the model/version table is embedding drift.** A mixed
  index cannot be scored against an earlier recall measurement. Call it out.
- **Group task failures by cause, not count.** §8's second query already does
  it. One expired credential produces dozens of rows; reporting "77 failed"
  without the cause implies a flaky system rather than one stale token.
  `GoogleAuthExpired` means the Google OAuth project is in Testing status, which
  expires refresh tokens after 7 days → `make google-auth`.
- **Never report one "header-only email" total.** Bodies are fetched only for
  routed mail — `gmail_sync.BODY_OWED` is `triage_status IN ('matched',
  'assigned') AND body_fetched_at IS NULL`. A `filtered` or `personal` email
  with no body is the rule working correctly: it saves an API call and avoids
  storing someone's private mail. The only real debt is §6's `bodies_owed`.
  (A snapshot on 2026-11-19 reported 219 body-less emails as a suspected gap in
  task derivation. They were precisely the filtered, personal and unrouted
  rows — the rule, not a defect. This is why the query is split by triage
  status rather than totalled.)
- **Report the direction split.** Since the I5 ledger work, direction is the
  pipeline's central distinction — `days_quiet` counts only from inbound, and
  `ball_in_court` is derived from it. An aggregate email count can no longer
  answer "how much of this corpus is the employer speaking versus the owner?"
  Direction is **derived, not stored**: `NOT ('SENT' = ANY(labels))`, copied
  from `services/ledger.py`. If that definition moves, `queries.sql` must move
  with it; flag the duplication if you notice them disagree.
- **Note that retrieval covers notes only.** `chunks.note_id` is `NOT NULL`, so
  no email body is in the vector index however much email text has accumulated.

End with what is worth acting on, in priority order, separated from what is
merely worth knowing. If a number cannot be explained, say that plainly instead
of inventing a reason.

### Compare against the previous snapshot

```bash
ls -1 ../../job_copilot_learning/corpus_stats/corpus_status_*.md | tail -2
```

If an earlier snapshot exists, add a short **Change since `<date>`** section with
the deltas that matter (notes, emails, chunks, pending proposals, failed tasks).
Growth in `pending` proposals or `failed` tasks between two snapshots is the
signal this file exists to surface — a backlog building up is invisible in any
single reading.

# job_copilot — Job Search Tracker

A personal job-search pipeline tracker: a Teal-quality opportunity database with a
Granola-fed meeting/notes timeline. The app DB is the source of truth; the UI is the
baseline writer and ingest tools (Granola now; email + LLM later) are progressive
writers into the same tables through one service layer.

**Status: MVP complete.** All work packages merged; the PRD §8 core loop passes end
to end against the live Granola API. 124 backend tests, `ruff check` + `ruff format`
clean, `tsc -b` clean.

Spec: [`requirements/PRD.md`](requirements/PRD.md) ·
Work breakdown: [`requirements/agent_work_packages.md`](requirements/agent_work_packages.md) ·
Interview notes: [`WHAT_I_LEARNED.md`](WHAT_I_LEARNED.md)

## What it demos

* **Pipeline home** — funnel bar with per-status counts and click-to-filter, an
  opportunities grid (terminal statuses hidden by default), inline status changes
  that auto-log to history, and create-with-only-a-company-name.
* **Opportunity detail ("the tracker")** — every field inline-editable, a JD panel,
  contacts, and a unified **activity timeline** merging notes, meetings, emails and
  status changes into one date-ordered feed.
* **Sync (Granola)** — one-click read-only pull of recorded meetings into an
  unassigned inbox, badged New / Update available / Up to date, with attach-to-
  opportunity, create-new-opportunity-from-meeting, and dismiss.

## Stack & ports

| | |
|---|---|
| Backend | FastAPI, Python 3.13, `uv`, `psycopg` 3 — **:8002** |
| Frontend | Vite + React 19 + TypeScript + Tailwind v4 + TanStack Query, Node 22 — **:5175** |
| DB | Postgres 17 (`pgvector/pgvector:pg17`) in Docker — host port **5435** |

No AI/LLM dependencies in MVP. The pgvector image is used now so the AI-merge phase
(PRD §10, Phase 4) needs no DB swap.

## Run it

Docker Desktop must be running in every mode below — Postgres is a container,
and the backend, frontend and worker run natively.

### One-time setup

```bash
nvm use                                  # Node 22 (.nvmrc)
cp backend/.env.example backend/.env     # then fill in the keys you have — see Secrets
cd backend && uv sync
```

### `make dev` — the normal way

```bash
make dev        # Postgres + migrations + backend + frontend + worker
make help       # every target
```

One command, one terminal, output interleaved, and **one Ctrl-C stops all
three processes**. It brings Postgres up with the right `-p job_copilot` flag,
waits until it actually accepts connections, runs `alembic upgrade head`,
installs frontend dependencies on the first run, then starts:

| process | where |
|---|---|
| backend | <http://localhost:8002/docs> |
| frontend | <http://localhost:5175> |
| worker | no port — embeds and extracts new notes. `cd backend && uv run python -m app.worker --status` shows its queue |

**The worker spends money.** It extracts new notes with the Anthropic key in
`backend/.env`, bounded by `extract_daily_limit` and only for text changed after
`extraction_cutover` (`app/config.py`). Without a key it embeds and skips
extraction.

`make stop` stops the Postgres containers and keeps the data volume.

### `make dev` in tmux — keep it running without a terminal open

The same command, inside a tmux session you can detach from and come back to:

```bash
tmux new -s job_copilot          # from the repo root
make dev
# detach: Ctrl-b d      — everything keeps running
tmux attach -t job_copilot       # come back to the interleaved output
# stop:   attach, then Ctrl-C    — the same one-Ctrl-C shutdown as above
```

Start it interactively, as above, rather than `tmux new -d … 'make dev'`: if a
step fails the session closes with the window, and the error goes with it.

A tmux session does **not** survive a reboot. Afterwards, start Docker Desktop
and run the two commands again; `make dev` re-runs migrations, which no-op when
the schema is already current. A detached session also keeps the worker running
— and spending — until you stop it.

### By hand, one piece at a time

What `make dev` does, for when you want one process on its own:

```bash
# 1. database  — ALWAYS pass -p job_copilot              (= make db)
docker compose -p job_copilot up -d

# 2. schema — idempotent; safe to re-run after every pull  (= make migrate)
cd backend && uv run alembic upgrade head

# 3. backend  → http://localhost:8002   (docs at /docs)
cd backend && uv run uvicorn app.main:app --reload --port 8002

# 4. frontend → http://localhost:5175   (new terminal)
cd frontend && npm install && npm run dev

# 5. worker   (new terminal; --once drains what's due and exits)
cd backend && uv run python -m app.worker
```

`python -m app.seed` is deliberately **not** in any of the above. It refuses any
database whose name does not end in `_test` (`app/dbsafety.py`), because the
local `job_copilot` database holds the real pipeline. Run it by hand, against a
disposable database.

Verify: `curl http://localhost:8002/api/health` →
`{"status":"ok", ..., "db_connected":true, "granola_configured":false}`

Tests: `cd backend && uv run pytest` · Types: `cd frontend && npm run lint`

**Tests run against a separate Postgres container**, never the dev one:

| | container | host port | database | credentials |
|---|---|---|---|---|
| dev | `job_copilot_pg` | 5435 | `job_copilot` | `dev` / `devpass` |
| test | `job_copilot_pg_test` | 5436 | `job_copilot_test` | `test` / `testpass` |

Both start with `docker compose -p job_copilot up -d`. The suite **drops every
table** on each run, so the isolation is deliberate and layered: a different port,
different credentials (dev's password is rejected outright), and a guard in
`tests/conftest.py` that refuses any database whose name doesn't end in `_test` —
a `raise`, not an `assert`, so `python -O` can't strip it.

`conftest.py` builds the test DB by running the real migrations (0001 → head), so a
fresh clone needs nothing but the compose stack up, and a broken migration fails the
suite instead of hiding. Override the target with `JOB_COPILOT_TEST_DATABASE_URL`
(that's the hook CI uses to point at a service container).

The test container has **no named volume** — its data is meant to be disposable and
goes away with `docker compose down`. Only dev data persists.

Lint note: `ruff check` and `ruff format --check` catch different things — run both.

Stop the DB: `docker compose -p job_copilot down` (add `-v` to delete the volume).

## Database migrations

**Every schema change is an Alembic revision. There is no other path.**

```bash
cd backend
uv run alembic upgrade head                       # apply outstanding migrations
uv run alembic current                            # what this DB is at
uv run alembic revision -m "add notes.folder_id"  # new (empty) revision to fill in
```

There is **no SQLAlchemy ORM here**, so `--autogenerate` cannot work: `env.py` sets
`target_metadata = None` and there is no model layer for Alembic to diff a database
against. Migrations are hand-written raw SQL through `op.execute` — write both
`upgrade()` and `downgrade()` yourself.

`app/schema.sql` is **frozen** as the revision-0001 baseline: it's the snapshot 0001
replays for a brand-new database, not a live description of the schema. Editing it
changes nothing about any existing database and silently desynchronizes the baseline
from the migration chain. To change the schema, add a revision.

The old `python -m app.apply_schema` entry point has been **deleted**. It applied the
baseline `schema.sql` directly, which produced a database missing every migration
after 0001 *and* carrying no `alembic_version` row — so the next `alembic upgrade
head` would try to replay the baseline over existing tables. Use `alembic upgrade
head`, or `python -m app.seed --reset` for a clean dev rebuild.

## Secrets

`backend/.env` is gitignored and must never be committed — it holds the Granola
workspace key (`grn_…`). `backend/.env.example` documents every variable.
The app boots fine without the key: `/api/health` reports
`granola_configured:false` and sync returns a 200 with `skipped_reason`.

### Google (Gmail + Calendar, read-only)

Needed only for email and calendar ingest
([`requirements/email_calendar_plan.md`](requirements/email_calendar_plan.md)).
Everything else runs without it. One-time setup, in the Google Cloud console,
signed in as the account the job search runs through:

1. Create a project. Under **APIs & Services → Library**, enable the
   **Gmail API** and the **Google Calendar API**.
2. **OAuth consent screen:** user type External; add the scopes
   `gmail.readonly` and `calendar.readonly`; add yourself as a test user.
3. **Credentials → Create credentials → OAuth client ID**, application type
   **Desktop app**. Download the JSON to `backend/.google/client_secret.json`.
4. `make google-auth` opens the browser for consent and stores a refresh token
   at `backend/.google/token.json` (owner-only). `make google-whoami` checks it.

`backend/.google/` is gitignored. The token can read the whole mailbox, so
treat it like the API keys in `.env`. A project left in **Testing** status
issues refresh tokens that expire after 7 days; the app then says to run
`make google-auth` again rather than reporting no new mail.

## Layout

```
backend/app/
  config.py           settings (pydantic-settings) — the only place secrets are read
  db.py               psycopg helpers: query / query_one / execute / transaction
  enums.py            FROZEN shared enums  ← mirrored by frontend/src/lib/enums.ts
  models.py           FROZEN Pydantic request/response shapes + the timeline union
  schema.sql          the revision-0001 baseline snapshot — DO NOT edit (see below)
  db_migrate.py       programmatic Alembic runner (used by seed.py + the tests)
  seed.py             `python -m app.seed [--reset]` — dev fixture data
backend/alembic/
  versions/           ONE FILE PER SCHEMA CHANGE — hand-written raw SQL
  granola_client.py   read-only Granola HTTP client (WP1.4)
  routers/            one file per work package; no SQL, no business logic
  services/           THE service layer — the only place SQL lives, split per domain
frontend/src/
  lib/enums.ts        FROZEN mirror of enums.py
  lib/api.ts          FROZEN TS types + one typed fn per endpoint + query keys
  App.tsx             FROZEN app shell: route table + nav
  pages/              one file per screen (WP2.1 / 2.2 / 2.3)
```

## Contracts (frozen in Wave 0)

Downstream work builds against these; changing one means telling every other agent.

* **Tables** — `opportunities`, `contacts`, `notes` (notes *and* meetings, single-table
  inheritance), `emails`, `status_changes`, plus `sync_state` (the Granola cursor).
  Closed sets are stored as TEXT and validated in the app layer, never as DB enums.
* **Service split** — `services/opportunities.py` (WP1.1), `services/notes.py` (WP1.2),
  `services/emails.py` (WP1.3), `services/timeline.py` (WP1.2),
  `services/granola.py` (WP1.4). Import DAG is documented in `services/__init__.py`
  and must stay acyclic.
* **Timeline** — an API-computed merge of notes + emails + status changes returned as
  a discriminated union on `type`: `note | meeting | email | status_change`, each with
  `{type, id: "<type>:<row id>", occurred_at}` plus one payload field. Newest first.
* **Endpoints** — exactly PRD §6; asserted by
  `backend/tests/test_contracts.py::test_frozen_endpoint_surface`.

Two corrections were made to the freeze after it was set, both surfaced rather than
diverged silently (see [`requirements/spike_findings_granola.md`](requirements/spike_findings_granola.md)):
`notes.sync_status` gained a persisted column (the model defined the field but the
schema gave it nowhere to live, so inbox badges reset on every reload), and the
Granola client's endpoints were corrected — the real resource is `GET /notes`, not
`/documents`, which 404s.

## Granola integration notes

Read-only, GET only, never writes back. Verified against the live API:

| | |
|---|---|
| Endpoints | `GET /notes`, `GET /notes/{id}`, `GET /folders` |
| Page size | `page_size` (max 30) — `limit`/`per_page` are **silently ignored** |
| Cursor | `updated_after=<iso8601, ms precision>` — `since` is **silently ignored** |
| Dedup key | note `id` → `notes.external_id` with `source='granola'` |
| Folders | `folder_membership` → the **leaf** only, as `external_folder_id` + cached `_name`. Array order is **not** leaf-first — derive it structurally |
| Transcripts | `GET /notes/{id}?include=transcript` — inline, one request. The dedicated `/transcript` endpoint pages at **50 segments** |
| Summaries | `summary_markdown` (preferred, keeps structure) and `summary_text` (same content, markup stripped) |
| Raw typed notes | **not exposed** as of 2026-08-15 — the API returns only Granola's AI output, so `notes.body` stays NULL |

Hand-typed notes (no calendar event) come back with full summaries, so they ingest
identically to recorded meetings.

**Re-sync applies updates, split by ownership.** When Granola's `updated_at` beats
the stored `source_updated_at`, the columns Granola produced — `title`,
`ai_summary`, `occurred_at`, `attendees`, `transcript` — are refreshed in place.
The columns a human owns — `opportunity_id`, `dismissed_at`, `contact_id`, `kind` —
are never written, so attaching or dismissing a note survives every future sync.
Still idempotent: no duplicate rows, and a run that finds nothing newer writes
nothing at all.

The `Updated` badge marks a row that was just refreshed, and clears itself on the
next sync (the write advances the stored stamp, so the comparison stops firing).
It used to be permanently stuck on, because the stamp was never advanced.

**The sync cursor.** `sync_state.last_synced_at` is derived from the newest
`updated_at` we actually received, minus a small overlap
(`granola_cursor_overlap_minutes`, default 5) — never from the local clock, and
never advanced by a run that came back empty. Comparing a local wall clock against
Granola's server-side `updated_at` made the cursor a one-way ratchet: anything
behind it (clock skew, a note edited mid-run, a cursor planted before we had ever
read the workspace) was unreachable forever, since the cursor only moved forward.
Seeding therefore plants **no** cursor — an empty `sync_state` is what makes the
first sync a real first sync.

**The lookback dial.** "Sync now" takes a `lookback` — `since_last_sync` (default,
the stored cursor), `7d`, `90d`, or `everything` (no filter). A fixed lookback and
a high-water-mark cursor are the same mechanism at different settings, so the
overlap is simply the knob. `everything` is the recovery setting: reaching further
back is always safe because the upsert is idempotent and can't un-attach or
un-dismiss anything.

**`force_refresh`.** The lookback dial controls *which notes we fetch*;
`force_refresh=true` controls *whether we rewrite what we already hold*. It exists
because the stamp gate can't see **our own** schema changing: when we start
ingesting a field we used to drop (transcripts, folders), every stored row is stale
in a way `source_updated_at` cannot express — Granola's copy never changed, ours
just never had the data. A normal re-sync reports `up_to_date` and writes nothing.

```bash
# full re-ingest, e.g. after adding a new ingested field
curl -X POST 'localhost:8002/api/granola/sync?lookback=everything&force_refresh=true'
```

Human-owned columns are still never written, so this is safe to run at any time.

**Folders are a hint, never an attachment.** Granola files notes under leaf folders
named `{company} - {POC}` — the same shape as the Add-Opportunity form — beneath
funnel-ish parents (`Jobs Active`, `Applied`, `Jobs Not Selected`). Sync caches the
**leaf** as `external_folder_id` (identity) plus `external_folder_name` (a display
cache refreshed each sync). The parent is deliberately ignored: `opportunities.status`
owns pipeline stage, and a second source of truth for it would only drift.

Keying on the id rather than the name means renaming a folder in Granola — which is
exactly what happens as `tbd - Sam Ortiz` becomes a real company — is a non-event.
Not every note has a folder, and attaching stays a human decision.

**Transcripts** are stored as readable turns, not raw segments:

```
Them: Hey Matt, how are you?

Me: Good thanks. Shall we start?
```

Consecutive same-speaker segments are merged (Granola emits utterance-level
fragments — 185 for a 45-minute call, many of them a single word), and timestamps
are dropped. Both choices target the Phase 4 RAG source: an embedding of `"Yeah."`
carries no signal, and `occurred_at` already anchors the meeting in time. Speaker
labels are only `Me` / `Them` — the API's `speaker` object carries attribution, not
names.

## Known limitations (deferred to Phase 2)

* **A refresh beats a hand-edit.** Granola owns `title` / `ai_summary` /
  `occurred_at` / `attendees` / `transcript` on a `source='granola'` row, so if you
  rename one of those meetings in the UI and Granola later bumps that note, your
  edit is replaced. Per-field dirty tracking would fix it; it isn't worth the
  machinery yet. `body` and `meeting_type` are never touched.
* **A wide lookback is slow — ~20s for 57 notes.** Granola's list envelope is thin,
  so every row needs its own `GET /notes/{id}`, and that loop is sequential (~3
  req/s). Parallelising it would blow the documented 25-req/5s burst limit
  immediately; the 429 backoff in `granola_client` exists so that change is
  survivable, but it hasn't been made.
* **A re-sync resets untriaged `new` badges** to `up_to_date`: the badge records
  what the last sync did, not what you've triaged. Widening the dial re-reads notes
  you already have and clears their `new` flag.
* **`attach → new_opportunity` isn't transactional** across service modules, since
  connections are per-call. Ordered safely (the opportunity is created first), but a
  failure mid-way can leave an empty opportunity.

## Non-goals (MVP)

Writing back to Granola (its public API is read-only), Gmail sync, LLM features,
Teal CSV import, automated bookmark triage. See PRD §1.

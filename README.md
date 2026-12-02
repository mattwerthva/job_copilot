# job_copilot

A personal job-search copilot. It starts as a pipeline tracker (opportunities,
contacts, a unified activity timeline) and grows LLM features on top of the
data it already holds: extraction with a human approval gate, a streamed
interview-prep brief, chat over every meeting with measured retrieval, and a
tool-using agent whose writes are suggestions a person approves.

Meetings come in from **Granola** and mail from **Gmail**, both read-only. The
app database is the source of truth; every writer (the UI, the ingest jobs, the
LLM, the agent) goes through one service layer.

**Status:** in daily use, single-user and local. Phases A–C are tagged
(`v0.3.0`–`v0.5.0`); Phase E (agents) is in progress. Where things stand:
[`requirements/ROADMAP.md`](requirements/ROADMAP.md) · what shipped:
[`CHANGELOG.md`](CHANGELOG.md).

## What it does

| | |
|---|---|
| **Pipeline + tracker** | Funnel by stage, an opportunity grid, inline-editable detail pages, contacts, JD capture, and one timeline merging meetings, notes, mail and status changes. A duplicate opportunity merges into the keeper, with a dry-run preview of what moves. |
| **Granola ingest** | Read-only sync of meetings, transcripts and typed notes. Folder names (`{company} - {contact}`) auto-match to opportunities or propose new ones. Human-owned columns are never overwritten by a re-sync. |
| **Gmail ingest** | Read-only OAuth. Job-related threads are admitted by rules, matched to opportunities by domain and contact, and land in a triage queue (attach, pass, mark personal). Mail has a direction: "days quiet" counts only from the employer's side, and stale sync is flagged. |
| **Extract → approve** (Phase B) | The model reads notes and proposes field values (salary, work mode, JD URL, company blurb…), each with an evidence quote. Nothing is written until a person accepts it, field by field. |
| **Prep brief** (Phase C) | A streamed (SSE) brief for one opportunity, built from every note and transcript behind a cached prompt prefix. Stored with a fingerprint of what it read. |
| **Corpus chat** (Phase C) | Ask across the whole pipeline. Per question: send the full scoped context, or retrieve the top-k chunks (Voyage embeddings in pgvector). |
| **Agent** (Phase E) | A hand-written tool-use loop over read tools (list → detail → search, a whole stage in one `review_pipeline` call, and the role's mail) plus two write tools that only file **proposals and suggestions** for a person to accept, with evidence quoted from a note or an email. Iteration cap, per-run tool allowlist, every step traced and replayable. |
| **Pipeline sweep** (Phase E) | The agent run with nobody watching: code picks the roles that have gone quiet by a per-stage rule, and the model decides what is owed and files suggestions. It runs as a worker task from a "Run sweep" button or `make sweep` on cron, capped at 3 runs a day, and refuses on stale mail. |
| **Background worker** | A Postgres-backed task table and a polling worker for embedding, extraction and mail sync. Tasks are derived from data state, retried with backoff, and capped by a daily spend limit. |

## Measured, not assumed

Every LLM feature shipped with a measurement against the real corpus. Each row
is **one dated run, not a live counter** — the corpus has grown since, and these
numbers are kept as recorded so a later implementation can be scored against
them.

| run | result |
|---|---|
| Extraction, retroactive pass · 2026-09-02 | 93 notes read for **$1.98** (Batch API); of 210 proposals, **193 accepted / 4 rejected** by hand |
| Retrieval recall · 2026-09-03 | **92% @5** on a fixed question set; `@10` bought nothing, so `k=5` |
| Retrieval vs. full context · 2026-09-03 | **85% less context, but higher cost** ($8.91 vs $8.61): unique prefixes defeat prompt caching. It **halves time to first token** (12.4s vs 26.1s). Groundedness is a wash (0.73 vs 0.74) |
| Agent vs. one-shot brief, same opportunity · 2026-10-15 | agent $0.27 / 7 calls / 42s from summaries; brief $0.42 / 1 call / 53s from every transcript. Both useful, with different emphasis |
| Status brief, per-role reads vs. one batch read · 2026-11-30 | hit the 10-call cap at 108s / ~$0.42; with `review_pipeline`, **6 calls / 81s / ~$0.33**, 4 reads instead of 21 |
| First unattended sweep · 2026-11-30 | 8 rule-picked roles, 7 calls / 82s / ~$0.46; 5 follow-ups filed (4 citing email), all 5 judged right on review |

The eval harness (`backend/evals/`) existed before retrieval did, so the
baseline was recorded before there was anything to compare it with. Results
are keyed by `(run_id, question_id, arm)` so a later implementation can be
scored against the same numbers. Detail: [`007_phase_c_plan.md`](requirements/007_phase_c_plan.md),
[`012_phase_e_plan.md`](requirements/012_phase_e_plan.md).

## Design rules

- **LLMs propose, people decide.** Extraction and the agent's field changes
  become proposals; the agent's other actions become suggestions. No model
  path can change pipeline state on its own. This
  is enforced by which tables the code can reach, not by the prompt.
- **One service layer.** SQL lives only in `backend/app/services/`; routers
  call services. Closed sets are app-layer enums, not database enums.
- **One contract, mirrored by hand.** Alembic migrations ↔ `models.py` ↔
  `frontend/src/lib/api.ts` change in the same commit. The endpoint surface is
  asserted by `tests/test_contracts.py`.
- **Tests never call a paid or external API.** Granola, Gmail, Anthropic and
  Voyage are all exercised against stored fixtures.
- **Raw SDK first.** The Anthropic SDK is used directly: no agent or RAG
  framework. Framework re-implementations are planned as separate,
  measured passes (Phase D for retrieval, Phase F for agents). Their
  deferral and triggers are recorded in the ROADMAP.
- **Decisions are written down.** `requirements/` holds a plan per phase, with
  rejected alternatives and the measurements that settled them.

## Stack & ports

| | |
|---|---|
| Backend | FastAPI, Python 3.13, `uv`, `psycopg` 3, Alembic (raw SQL, no ORM) — **:8002** |
| Frontend | Vite + React 19 + TypeScript + Tailwind v4 + TanStack Query, Node 22 — **:5175** |
| DB | Postgres 17 + pgvector in Docker — dev **:5435**, test **:5436** |
| LLM | Anthropic Messages API (structured output, streaming, prompt caching, Batch API, tool use) |
| Embeddings | Voyage (`vector(1024)`) |

## Running it

This is a single-user tool built against real accounts, so a fresh clone runs
with an empty pipeline. Every integration is optional and the app boots without
any keys (`/api/health` reports which ones are configured). Sample data comes
from `python -m app.seed`, which only runs against a database whose name ends
in `_test`.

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
| worker | no port — embeds and extracts new notes, syncs mail. `cd backend && uv run python -m app.worker --status` shows its queue |

**The worker spends money.** It extracts new notes with the Anthropic key in
`backend/.env`, bounded by `extract_daily_limit` and only for text changed after
`extraction_cutover` (`app/config.py`). Without a key it embeds and skips
extraction.

`make stop` stops the Postgres containers and keeps the data volume.

### `make dev` in tmux — keep it running without a terminal open

```bash
tmux new -s job_copilot          # from the repo root
make dev
# detach: Ctrl-b d      — everything keeps running
tmux attach -t job_copilot       # come back to the interleaved output
# stop:   attach, then Ctrl-C    — the same one-Ctrl-C shutdown as above
```

Start it interactively, as above, rather than `tmux new -d … 'make dev'`: if a
step fails the session closes with the window, and the error goes with it. A
tmux session does not survive a reboot, and a detached session keeps the worker
running — and spending — until you stop it.

### By hand, one piece at a time

```bash
docker compose -p job_copilot up -d                              # = make db  (always pass -p)
cd backend && uv run alembic upgrade head                        # = make migrate
cd backend && uv run uvicorn app.main:app --reload --port 8002   # backend
cd frontend && npm install && npm run dev                        # frontend
cd backend && uv run python -m app.worker                        # worker (--once drains and exits)
```

Verify: `curl http://localhost:8002/api/health`

## Tests

```bash
cd backend && uv run pytest                                # ~630 tests
cd backend && uv run ruff check && uv run ruff format --check
cd frontend && npm run build                               # tsc + vite
```

**Tests run against a separate Postgres container**, never the dev one:

| | container | host port | database | credentials |
|---|---|---|---|---|
| dev | `job_copilot_pg` | 5435 | `job_copilot` | `dev` / `devpass` |
| test | `job_copilot_pg_test` | 5436 | `job_copilot_test` | `test` / `testpass` |

Both start with `docker compose -p job_copilot up -d`. The suite **drops every
table** on each run, so the isolation is layered: a different port, different
credentials, and a guard in `tests/conftest.py` that refuses any database whose
name doesn't end in `_test` — a `raise`, not an `assert`, so `python -O` can't
strip it. The test database is built by running the real migrations, so a
broken migration fails the suite. Override the target with
`JOB_COPILOT_TEST_DATABASE_URL`.

## Database migrations

Every schema change is an Alembic revision, hand-written as raw SQL through
`op.execute` with both `upgrade()` and `downgrade()`. There is no ORM, so
`--autogenerate` cannot work (`target_metadata = None`). `app/schema.sql` is
frozen as the revision-0001 baseline; editing it changes nothing about an
existing database.

```bash
cd backend
uv run alembic upgrade head
uv run alembic revision -m "add notes.folder_id"
```

## Secrets

`backend/.env` (gitignored) holds the keys; `backend/.env.example` documents
every variable. All are optional:

| key | enables |
|---|---|
| `GRANOLA_API_KEY` | meeting sync |
| `ANTHROPIC_API_KEY` | extraction, brief, chat, agent |
| `VOYAGE_API_KEY` | embeddings and the retrieval arm of chat |
| Google OAuth (below) | Gmail sync |

### Google (Gmail + Calendar, read-only)

One-time setup in the Google Cloud console, signed in as the account the job
search runs through:

1. Create a project; enable the **Gmail API** and the **Google Calendar API**.
2. **OAuth consent screen:** user type External; scopes `gmail.readonly` and
   `calendar.readonly`; add yourself as a test user.
3. **Credentials → OAuth client ID**, type **Desktop app**. Download the JSON
   to `backend/.google/client_secret.json`.
4. `make google-auth` runs the consent flow and stores a refresh token at
   `backend/.google/token.json` (owner-only). `make google-whoami` checks it.

`backend/.google/` is gitignored; the token can read the whole mailbox. A
project left in **Testing** status issues refresh tokens that expire after 7
days; the app then says to run `make google-auth` again rather than reporting
no new mail.

## Layout

```
backend/app/
  routers/            HTTP only — no SQL, no business logic
  services/           the service layer: all SQL, per domain
    extract.py        structured extraction → proposals.py (the approval gate)
    brief.py chat.py  streamed brief and corpus chat (SSE, cached prefixes)
    chunking.py embeddings.py retrieval.py   the RAG arm, behind a Retriever seam
    agent.py agent_tools.py suggestions.py   the tool loop, its tools, its write target
    ledger.py pipeline_review.py sweep.py    per-role quiet/direction, the batch read, the sweep
    tasks.py          the task table the worker drains
    granola.py gmail_sync.py mail_rules.py   ingest and matching
  worker.py           polling worker: derives due tasks from data state
  anthropic_client.py the single place the SDK is configured
  enums.py models.py  closed sets and Pydantic shapes (mirrored in frontend/src/lib)
  config.py           settings; the only place secrets are read
backend/alembic/versions/   one hand-written revision per schema change
backend/evals/              question set, arms, scoring (results gitignored)
backend/tests/              pytest, fixture-driven
frontend/src/
  lib/api.ts          typed client, one function per endpoint
  lib/stream.ts       SSE frame parsing
  pages/              Pipeline, Opportunity detail, Sync, Mail, Chat, Agent
requirements/         ROADMAP, per-phase plans, decision records
```

## Further reading

| you want | read |
|---|---|
| status, what's next | [`requirements/ROADMAP.md`](requirements/ROADMAP.md) |
| every design doc, with what it is and its status | [`requirements/README.md`](requirements/README.md) |
| the strategy behind the phase order | [`requirements/strategy.md`](requirements/strategy.md) |
| how a note becomes chunks and proposals | [`requirements/013_processing_pipeline.md`](requirements/013_processing_pipeline.md) |
| the agent's tool set | [`requirements/014_agent_goals_and_tools.md`](requirements/014_agent_goals_and_tools.md) |
| the sweep and the status brief | [`requirements/026_sweep_and_status_brief.md`](requirements/026_sweep_and_status_brief.md) |
| Granola sync behaviour and limits | [`requirements/granola_integration.md`](requirements/granola_integration.md) |
| the original product spec | [`requirements/PRD.md`](requirements/PRD.md) |

## Non-goals

Writing back to Granola or Gmail (both integrations are read-only; sending mail
is planned only as an approved suggestion on a separate send-capable token).
Multi-user, hosting and deployment: nothing in the app needs them yet.

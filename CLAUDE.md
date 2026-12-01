# CLAUDE.md — job_copilot

Project context shared by all agents and assistant sessions. Agent role
definitions live in `.claude/agents/` and are deliberately project-agnostic;
**this file holds everything specific to job_copilot** so the roles stay reusable.

## What this app is
A personal job-search pipeline tracker: a Teal-quality opportunity database with a
Granola-fed meeting/notes timeline. The app DB is the source of truth; the UI is the
baseline manual writer, and ingest tools (Granola, Gmail) and LLM features are a
progression of smarter writers into the same tables through one service layer. See
[requirements/PRD.md](requirements/PRD.md) for the full product spec.

## Stack (do not substitute)
- **Backend:** FastAPI + Python 3.13 + `uv`, `psycopg` (v3), Postgres 17 (pgvector image).
  Typed Pydantic models; routers under `backend/app/routers/`; settings in
  `backend/app/config.py` (pydantic-settings).
- **Frontend:** Vite + React 19 + TypeScript + Tailwind v4 + TanStack Query. Node 22.
- **Ports:** backend **8002**, frontend **5175**, Postgres **5435** dev / **5436** test
  (both container 5432). Two Postgres instances on purpose — see Testing below.
- **Docker compose project:** `job_copilot` (`docker compose -p job_copilot ...`).
- **LLM:** the Anthropic SDK directly, no agent/RAG framework (those are deliberate later
  passes — Phase D, Phase F). Embeddings: Voyage into pgvector.

## How to run
```bash
make dev        # Postgres + migrations + backend + frontend + worker. Ctrl-C stops all.
make help       # every target
```

`make dev` is the whole loop: it brings up Postgres with the right `-p` project
flag, **waits until it actually accepts connections**, runs `alembic upgrade
head`, installs frontend deps on first run, then starts both dev servers and
the task worker (`app/worker.py`) with their output interleaved. Backend
<http://localhost:8002/docs>, frontend <http://localhost:5175>.

**The worker spends money.** It extracts new notes with the Anthropic key in
`backend/.env` — bounded by `extract_daily_limit` in `config.py`, and only for
text changed after `extraction_cutover`. Without a key it embeds and skips
extraction.

The pieces, when you want one of them on its own:

```bash
docker compose -p job_copilot up -d                 # Postgres          (= make db)
cd backend && uv run alembic upgrade head            # schema           (= make migrate)
cd backend && uv run uvicorn app.main:app --reload --port 8002
cd frontend && npm install && npm run dev            # http://localhost:5175
```

`python -m app.seed` is deliberately **not** in any make target: it refuses any
database whose name does not end in `_test` (`app/dbsafety.py`), and the local
database is the real pipeline. Run it by hand, against a disposable database.

The `Makefile` is written for **GNU Make 3.81**, which is what macOS ships —
`.ONESHELL` does not exist there and is silently ignored, so every multi-line
recipe is one backslash-joined logical line. The header comment explains why
this is a correctness constraint rather than a style choice.

## Architecture invariants
- **SQL lives only in the service layer.** Routers call services; services own SQL
  (`backend/app/db.py` has the helpers). Never write SQL in a router.
- **Closed sets are app-layer enums, not DB enums** (`backend/app/enums.py` + Pydantic).
- **Provenance** (`source`) is stamped on written `notes`/`emails` rows; opportunities and
  contacts are UI-owned in the MVP.
- **Granola ingest is read-only** and fixture-driven in tests (never hits the network).
- **The contract is frozen and mirrored by hand:** `backend/app/schema.sql` (baseline) +
  Alembic migrations ↔ `backend/app/models.py` ↔ `frontend/src/lib/api.ts`. If one shape
  changes, change its mirror in the same commit. Don't silently diverge — surface it.

## Database migrations — Alembic
Schema changes go through Alembic (`backend/alembic/`), run with
`cd backend && uv run alembic upgrade head`. There is **no SQLAlchemy ORM** — migrations
are hand-written raw SQL via `op.execute` (`target_metadata = None`, no autogenerate).
`app/schema.sql` is frozen as the revision-0001 baseline; new changes are new revisions.

## Testing
`cd backend && uv run pytest` — runs against a **separate Postgres container**
(`job_copilot_pg_test`, port 5436, user `test`), built by running the real migrations.
The suite drops every table each run, so it must never point at dev: `conftest.py`
refuses any database whose name doesn't end in `_test`. `cd backend && uv run ruff check`.
Frontend: `cd frontend && npm run build` (tsc + vite).

## This repo is shared — no real people, no live pipeline

**This app ingests real job-search data. None of it belongs in the repo.** The
repo is shared with selected people; the database is not.

Never write into code, comments, docs, commit messages, tests, or fixtures:

- **Names of real recruiters, interviewers, or hiring managers.**
- **Companies Matt is actually talking to**, and above all *which stage they
  reached* — "Initech — Jobs Not Selected" is a public record of a rejection
  involving someone else's name.
- Real email addresses or phone numbers, or Matt's own personal details
  (salary floor, financial pressure, candid self-assessment).

**Use the fictional cast already in this repo** instead — companies: Acme,
Globex, Initech, Northwind, Contoso, Helix Systems; people: Sam Ortiz, Dana
Whitfield, Riley Chen, Alex Moreau, Jordan Ellis. Keep the *shape* real
(`{company} - {POC}` folder names, `.example` domains) because the shape is
what the docs and tests are teaching; only the values are invented.

Granola note ids (`not_…`) and folder ids (`fol_…`) are fine — opaque without
the API key.

Before sharing or pushing, sweep for leaks:

```bash
git grep -niE "<real name>|<real company>" -- .   # tracked files
git log --all --format='%s%n%b' | grep -iE "..."  # commit messages leak too,
                                                  # and are far harder to scrub
```

*This is a real correction, not a hypothetical: 14 occurrences across 7 files
plus two commit messages had to be scrubbed on 2026-08-17, one of them already
pushed.* Commit messages are the expensive part — check before committing,
because fixing them afterwards means rewriting history.

## Who this repo's documentation is for

`requirements/*.md` and `CHANGELOG.md` are **engineering decision records for
maintainers and collaborators**: what was built, why, what was rejected, and what
was measured. Write them for someone who has to change this code.

Notes written for any other reader — personal journals, learning retrospectives,
progress reflections — live **outside this repo**, in the sibling
`job_copilot_learning/` folder, which is part of the parent workspace and has no
remote. The audience test, the vocabulary to watch for, and the pre-commit sweep
are in the workspace `ai_learning/CLAUDE.md`; that file is loaded automatically
for any session rooted here.

Domain language is *not* an exception to this. "Prepare me for the next
interview" is a feature, `interviewing` is a pipeline stage, "ingest job
descriptions" is a capability. That vocabulary is what the app **is**, and it
belongs here.

## Where to look

[`requirements/ROADMAP.md`](requirements/ROADMAP.md) is the entry point —
phases, steps and status on one screen, and a map of which document answers
which question. It holds status only; the reasoning lives in `next_steps.md`
and the per-phase build plans.

## Workflow conventions
- **Version control:** see the workspace `ai_learning/CLAUDE.md` — assistants may
  commit here *after the maintainer approves the drafted message*, and never push.
  Don't restate the rule in this file; one source of truth, same reason migrations
  beat editing `schema.sql`.
- **CHANGELOG travels with the change.** A `feat`/`fix` commit, or one that adds a
  migration, adds its own bullet under "Unreleased" in `CHANGELOG.md` in the same
  commit. Batching it into a later docs pass is how the published changelog fell a
  month and 18 commits behind (caught up 2026-12-01).
- **Keep changes focused** — this is a real app grown incrementally, not a monolith rewrite.

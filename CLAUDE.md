# CLAUDE.md — job_copilot

Project context shared by all agents and assistant sessions. Agent role
definitions live in `.claude/agents/` and are deliberately project-agnostic;
**this file holds everything specific to job_copilot** so the roles stay reusable.

## What this app is
A personal job-search pipeline tracker: a Teal-quality opportunity database with a
Granola-fed meeting/notes timeline. The app DB is the source of truth; the UI is the
baseline manual writer, and ingest tools (Granola now; email + LLM later) are a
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
- No AI/LLM dependencies in the MVP (they arrive in a later phase — PRD §10).

## How to run
```bash
docker compose -p job_copilot up -d                 # Postgres
cd backend && uv run alembic upgrade head            # schema (Alembic; see below)
cd backend && uv run python -m app.seed              # optional dev fixture (idempotent)
cd backend && uv run uvicorn app.main:app --reload --port 8002
cd frontend && npm install && npm run dev            # http://localhost:5175
```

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

## Workflow conventions
- **Version control:** see the workspace `ai_learning/CLAUDE.md` — assistants may
  commit here *after the maintainer approves the drafted message*, and never push.
  Don't restate the rule in this file; one source of truth, same reason migrations
  beat editing `schema.sql`.
- **Keep changes focused** — this is a real app grown incrementally, not a monolith rewrite.

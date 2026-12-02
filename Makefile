# One command to run job_copilot locally.  `make dev` is the whole thing.
#
# This replaces four commands across three terminals (CLAUDE.md "How to run"),
# three of which carry a detail that is easy to get wrong: the `-p job_copilot`
# project flag, port 8002, port 5175.
#
# ── why a Makefile and NOT a docker-compose.dev.yml ──────────────────────────
# Running uvicorn and Vite in containers was considered and rejected. On macOS a
# bind-mounted `node_modules` plus Vite HMR through Docker Desktop's filesystem
# layer is measurably slower than native, and it adds a "my change did not
# appear" failure mode that costs more attention than three terminals ever did.
# Compose earns itself when the APP needs containerising — i.e. when there is a
# deploy target. There isn't one; this is a single-user local tool.
# Recorded in requirements/strategy.md §8.
#
# ── WRITTEN FOR GNU MAKE 3.81, WHICH IS WHAT macOS SHIPS ─────────────────────
# Not a style preference — a correctness constraint, and it cost a rewrite to
# learn. `.ONESHELL` (run a whole recipe in ONE shell) arrived in GNU Make 3.82;
# macOS has shipped 3.81 since 2006. On 3.81 the directive is not an error, it
# is SILENTLY IGNORED, and every recipe line gets its own shell — so a `for`
# loop split across lines dies with "unexpected end of file", and, far worse,
# `cmd &` on one line and `wait` on the next waits on nothing, because the jobs
# belonged to a shell that already exited. The servers would start and
# immediately be orphaned.
#
# So: every multi-statement recipe below is ONE logical line, joined with `\`
# and `;`. That behaves identically on 3.81 and on modern make, and needs no
# `brew install make` for someone cloning this fresh.

SHELL := /bin/bash

# Postgres is a container; both dev servers run natively.
COMPOSE := docker compose -p job_copilot
BACKEND_PORT := 8002
FRONTEND_PORT := 5175

.PHONY: help dev db migrate stop clean-logs embed extract google-auth google-whoami mail-dryrun sweep

# Default target: `make` with no arguments explains itself rather than doing
# something. Starting servers is a thing you should have to ask for by name.
help:
	@echo "job_copilot — local development"
	@echo ""
	@echo "  make dev      Postgres + migrations + backend + frontend + worker, one Ctrl-C stops all"
	@echo "  make db       Postgres only (detached), waits until it accepts connections"
	@echo "  make migrate  alembic upgrade head"
	@echo "  make stop     stop the Postgres containers"
	@echo "  make clean-logs  delete dev-log folders under logs/ except the newest KEEP=5"
	@echo "  make embed    embed notes needing it (ARGS=\"--dry-run\" to preview)"
	@echo "  make extract  extract outstanding notes, asks first (ARGS=\"--dry-run\" ...)"
	@echo "  make google-auth    sign in to Google once (read-only Gmail + Calendar)"
	@echo "  make google-whoami  check the stored Google token; reads the profile only"
	@echo "  make mail-dryrun    measure the mail rules on real headers; stores nothing"
	@echo "  make sweep          queue one pipeline sweep for the worker (needs make dev running)"
	@echo "  make profile        the candidate's own docs, as the model sees them"
	@echo "                      ARGS=\"--full\" prints the text; ARGS=\"dismiss 99\" retires one"
	@echo ""
	@echo "  backend   http://localhost:$(BACKEND_PORT)/docs"
	@echo "  frontend  http://localhost:$(FRONTEND_PORT)"

## Postgres up, and WAIT until it actually accepts connections.
#
# The wait is not politeness. `compose up -d` returns once the container is
# created, which is well before Postgres is listening — so `make dev` would race
# its own database and alembic would fail with a connection refused that reads
# like a config problem rather than a timing one.
db:
	@$(COMPOSE) up -d
	@printf "waiting for postgres"; \
	for i in $$(seq 1 60); do \
		if docker exec job_copilot_pg pg_isready -U dev -d job_copilot >/dev/null 2>&1; then \
			echo " ready"; exit 0; \
		fi; \
		printf "."; sleep 1; \
	done; \
	echo " TIMED OUT after 60s" >&2; exit 1

## Schema to head. Safe to run every time — alembic no-ops when already current,
## and dumps to backups/ first when there is anything to apply.
migrate: db
	@cd backend && uv run alembic upgrade head

## THE TARGET. Everything up, output interleaved, one Ctrl-C takes it all down.
dev: migrate
	@[ -d frontend/node_modules ] || { echo "==> installing frontend dependencies (first run)"; ( cd frontend && npm install ); }
	@echo "==> backend  http://localhost:$(BACKEND_PORT)/docs"
	@echo "==> frontend http://localhost:$(FRONTEND_PORT)"
	@echo "==> worker   embeds and extracts new notes (status: cd backend && uv run python -m app.worker --status)"
	@echo "==> logs     logs/latest/{backend,frontend,worker}.log (one folder per run; prune with make clean-logs)"
	@echo "==> Ctrl-C stops all three"
	@echo ""
	@# Each process still prints to this terminal; `tee` also writes it to a
	@# per-run folder, so a crash outlives the scrollback. PYTHONUNBUFFERED
	@# because Python block-buffers a pipe: without it the line that explains a
	@# crash can die in the buffer with the process.
	@run=logs/$$(date +%Y-%m-%d_%H%M%S); mkdir -p $$run; ln -sfn $${run#logs/} logs/latest; \
	trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT; \
	( cd backend && PYTHONUNBUFFERED=1 uv run uvicorn app.main:app --reload --port $(BACKEND_PORT) 2>&1 ) | tee $$run/backend.log & \
	( cd frontend && npm run dev 2>&1 ) | tee $$run/frontend.log & \
	( cd backend && PYTHONUNBUFFERED=1 uv run python -m app.worker 2>&1 ) | tee $$run/worker.log & \
	wait

## The two LLM passes, by hand — for backfills, and when the worker is not
## running. The worker (`make dev`) does the same per-note work on new notes. Both select their own work from
## the database, so re-running either is a no-op once it has caught up.
#
# `extract` spends money (~$0.02 a note) and writes proposals into the real
# pipeline, so it keeps extract_all's own confirmation — no `--yes` here. Pass
# flags through ARGS, e.g. ARGS="--dry-run --opportunity 43,58".
embed: db
	@cd backend && uv run python -m app.embed_all $(ARGS)

extract: db
	@cd backend && uv run python -m app.extract_all $(ARGS)

## Google sign-in (016_email_calendar_plan.md I1). Opens a browser once; the
## refresh token lands in backend/.google/ (gitignored). Read-only scopes.
google-auth:
	@cd backend && uv run python -m app.google_auth login

google-whoami:
	@cd backend && uv run python -m app.google_auth whoami

## Ingest I2: the mail rules run on real headers, printed, never stored.
mail-dryrun: db
	@cd backend && uv run python -m app.mail_dryrun $(ARGS)

## The `kind='reference'` notes that sit in the prefix of every brief and chat
## turn. Read-only by default; `ARGS="dismiss <id>..."` retires a superseded
## document, which is reversible by re-attaching the note. See app/profile.py on
## why this is a CLI rather than a page.
profile: db
	@cd backend && uv run python -m app.profile $(ARGS)

## The pipeline sweep's trigger (026 S6) — the same POST as "Run sweep" on
## /agent, so a scheduled sweep and a clicked one take one path: queued, run by
## the worker, refused past `sweep_daily_limit` (429) or without a key (503).
## Needs `make dev` up: it asks the running backend, and the worker runs it.
## `--fail-with-body` exits non-zero on a refusal AND prints why, which is what
## a cron log needs. The crontab line is in requirements/026 § Built: S6.
sweep:
	@curl -sS --fail-with-body -X POST http://localhost:$(BACKEND_PORT)/api/agent/sweep; echo

## Stop the containers, keep the volume. Postgres holds the real pipeline data,
## so there is deliberately no `make clean` that would take the volume with it —
## see app/dbsafety.py on why this database is not disposable.
stop:
	@$(COMPOSE) stop

## By hand only: `make dev` never deletes anything. Removes every timestamped
## run folder under logs/ except the newest KEEP, naming each one. The glob is
## anchored to logs/20*, so nothing outside the run folders can match.
KEEP ?= 5
clean-logs:
	@ls -1d logs/20*/ 2>/dev/null | sort -r | tail -n +$$(( $(KEEP) + 1 )) | \
	while read -r d; do echo "removing $$d"; rm -r -- "$$d"; done; \
	echo "kept the newest $(KEEP) run folders under logs/"

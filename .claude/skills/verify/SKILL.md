---
name: verify
description: Run the full job_copilot check suite — backend tests, ruff lint, ruff format, and the frontend typecheck/build — and report what actually failed. Use before proposing a commit, after any backend or frontend change, or when asked to "verify", "check", "run the tests", or "make sure it still works".
---

# Verify job_copilot

Four checks. **Run all four even if an early one fails** — a partial answer hides
work. Report the real output; never say "should pass".

## Preconditions

Postgres must be up, or every backend test errors on connection:

```bash
docker compose -p job_copilot up -d
```

The suite builds its own `job_copilot_test` database by running the real Alembic
migrations (0001 → head) via `tests/conftest.py` + `app.db_migrate`. It never
touches the `job_copilot` dev database, so tests are safe to run against live dev
data. A broken migration surfaces here as a suite-wide failure, not a subtle one.

## The checks

```bash
cd backend
uv run pytest -q                        # 1. tests (needs the DB up)
uv run ruff check                       # 2. lint
uv run ruff format --check app tests    # 3. formatting
cd ../frontend
npm run build                           # 4. tsc -b && vite build — the typecheck
```

**`ruff check` and `ruff format --check` catch different things — run both.** Lint
finds unused imports and E501; format finds layout. Passing one says nothing
about the other.

There is no separate frontend test suite. `npm run build` runs `tsc -b` first, so
it *is* the typecheck — a type error fails the build.

## Reporting

- All green → say so with the counts (`146 passed`, `All checks passed!`).
- Something failed → show the actual error text and the file:line. Don't
  paraphrase a traceback.

### Formatting diffs you did not cause

`tests/test_opportunities.py` and `tests/test_timeline.py` have **pre-existing**
`ruff format` diffs unrelated to current work. Before reformatting anything,
check whether the file is one you touched:

```bash
uv run ruff format --diff app tests | grep '^---'   # which files disagree
git status --short                                   # which files are yours
```

Only format files in the intersection. Sweeping the other two inflates a diff
with unrelated churn and buries the real change.

## Fixing

`ruff check --fix` and `ruff format <specific-file>` are safe on files you own.
Re-run the full four afterward — a format pass can introduce an E501, and
reformatting is not verification.

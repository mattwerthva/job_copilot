# Phase A — data plumbing before AI features

**Purpose:** a self-contained build plan for the three (plus one optional) commits
that close the data gaps, so the extract-and-approve AI work in
[`next_steps.md`](./next_steps.md) §5 Phase B has something to write into.

**Strategy and rationale live in [`next_steps.md`](./next_steps.md)** — especially
§4c (extract, don't parse templates) and §4d (one role per opportunity).
This file is the *how*. Decision history is [`PRD.md`](./PRD.md) §12.

Written 2026-08-21, from a live measurement of the database.

---

## 0. State this plan assumes

| | |
|---|---|
| opportunities | 44 (43 pipeline + 1 reference) |
| distinct company names | 40 |
| notes | 81 (80 with transcripts, 74 attached) |
| transcripts | 1.09M chars (~273K tokens) |
| `jd_text` populated | 5 of 43 |
| `company_url` populated | **2 of 43** |
| migrations | at `0004` |
| tests | 163 passing |

Re-measure before starting; the corpus grew 19% in the three days before this
was written.

**Working agreement for this phase:** commit locally after each step, never
push. Draft the message to a file, show it, wait for approval — the commit
command always stands alone (`ai_learning/CLAUDE.md`).

---

## Commit 1 — `companies` table

### Why
Company-level facts (website, blurb, industry) are per-company, not per-role.
Today they would be duplicated across every role at the same employer, and
extraction is about to start writing them. Deciding where they land *after*
extraction runs means redoing the work and migrating data.

### The decision
**Full normalization.** New `companies` table; `opportunities.company_id` FK;
**drop `opportunities.company`**. One source of truth for a company's name, so a
rename cannot drift.

Renaming is a real workflow, not a hypothetical — `Contoso Consulting` became
`Contoso / Helix`. With a FK that is a one-row `UPDATE companies SET name = ...`
and every role at that company follows. With duplicated text it is a
find-and-replace that silently misses rows.

### ⚠️ `TBD` must not become a company

Measured today: **5 separate opportunities are named `TBD`**, plus one
`TBD — Dana @ LinkedIn`. They are six *different* unknown employers. A naive
`INSERT INTO companies SELECT DISTINCT company` merges them into one row, and
the first time one is renamed to a real employer, all six change.

**Rule: `TBD` is a display word, not data. Unknown company is `NULL`.**

The round trip, in full:

| | |
|---|---|
| stored | `company_id IS NULL` |
| displayed | `TBD` (label renders `TBD - {POC}`, as the grid does today) |
| user edits `TBD` → `Globex` | `find_or_create_company('Globex')` — reuse the existing row, else create |
| user edits `Globex` → `TBD` or blank | `company_id = NULL`; no row is created or deleted |
| a `companies` row named `TBD` | **never exists** |

So "TBD" only ever lives in the presentation layer. Nothing in the database
carries a magic string that every future reader has to special-case, and the
five current `TBD` opportunities stay five independent unknowns — renaming one
cannot touch the others.

Placeholder detection on backfill covers `TBD`, `TBD — …`, `tbd …`, `unknown`;
case-insensitive, prefix match. Anything ambiguous stays a real company row and
can be nulled by hand — under-matching is recoverable, over-matching silently
discards a real employer name.

This is the same lesson as rejecting a `background_data` *status* (PRD
Amendment D): don't overload a field with a magic value that every future reader
has to remember to special-case. Absence of knowledge is NULL.

### Setting a company reuses an existing pattern
`find_or_create_company(name)` mirroring the existing
`find_or_create_contact` (PRD Amendment A) — case-insensitive: reuse an existing
company or create one. So "change TBD to Globex" resolves to the existing
Globex row if there is one, else creates it. That is exactly the behaviour asked
for, and the codebase already has the shape.

### Work
- migration `0005`: create `companies (id, name UNIQUE CITEXT-ish, url, blurb,
  created_at, updated_at)`; add `opportunities.company_id` nullable FK
  `ON DELETE SET NULL`; backfill non-placeholder names 1:1; drop
  `opportunities.company`
- move `company_url` from `opportunities` → `companies.url` (it is populated on
  only 2 rows, so the backfill is trivial)
- service: `find_or_create_company`, and company resolution in
  `create_opportunity` / `update_opportunity`
- mirrors: `models.py`, `api.ts`, `enums.ts` if needed — **same commit**
- UI: company field becomes a typeahead over existing companies, same shape as
  `PocCombobox`
- tests: TBD rows stay unmerged; rename propagates to all roles at that company;
  find-or-create is case-insensitive; NULL renders as `TBD - {POC}`

### Two more things the backfill must not get wrong

Measured 2026-08-21, in addition to the `TBD` rows:

**1. Near-duplicate names where a POC got appended.** Two employers appear twice
each — once as `{Company}` and once as `{Company} - {POC}` — leftovers from the
Granola folder naming convention. Mechanically they backfill to two `companies`
rows for one employer.

*Do not try to auto-merge them.* Stripping a ` - {suffix}` is a guess, and a
real company name can contain a hyphen (`Northwind/Globex`, `Contoso / Helix` are
both live). Backfill mechanically, then print a short "these look like the same
employer" list for the human to resolve. Under-merging is a two-minute fix;
wrongly merging two real employers silently corrupts the pipeline.

**2. The `kind='reference'` row must get `company_id = NULL`.** The profile
container is named like an opportunity but is not one, and it should not create
a `companies` row. Filter on `kind = 'pipeline'` when backfilling.

### Blast radius (expect breakage; it is mechanical)
`opportunities.company` is `NOT NULL` and referenced by the grid, the
`{company} - {POC}` label, `AddOpportunityForm`, `api.ts`, and ~10 tests. The
frontend typecheck and the suite will find them all — that is the frozen-mirror
rule working, as it did for `kind`.

### Defer, documented
Company **merge** (two rows turn out to be one employer) has no UI. Rare enough
to do by hand for now; note it if it happens twice.

---

## Commit 2 — JD ingest

### The requested behaviour
1. When `jd_text` is empty and a `jd_url` exists → fetch the URL, store the text
2. When a synced note has "JD" in its title → offer it as the JD source
3. Paste JD **url and/or text** directly in the UI
4. Setting text populates `jd_blurb` when the blurb is empty
5. Changing the URL re-triggers text + blurb
6. JD renders **markdown**

### Judgment calls (adjust freely later)

**Paste is the primary path; fetching is best-effort.** Job boards are heavily
JS-rendered and bot-blocked (LinkedIn, Workday). Measured `jd_url` values today
include Greenhouse, Workday and a company careers page — Greenhouse will likely
work, Workday likely will not. So: attempt the fetch, **fail visibly and leave
paste available**, never block on it. A fetch that silently returns nav
boilerplate is worse than no fetch.

**`jd_blurb` currently holds URLs, not blurbs** — measured: 3 of 4 populated
blurbs are URLs. Treat those as mis-filed data: on first edit, move a
URL-shaped blurb into `jd_url` and clear the blurb.

**Blurb generation is NOT in this commit.** Deriving a real summary from JD text
is LLM work, which is Phase B. Interim: blurb = first non-empty paragraph,
truncated. Documented as a placeholder so it is not mistaken for a feature.

**"Note with JD in title" is a proposal, never automatic.** Title conventions
are the implicit-knowledge trap this project keeps avoiding (folder array
position, `_dev`). Surface it as a suggestion the human accepts.

### Work
- `jd_url` / `jd_text` editable in the UI (textarea + url field)
- best-effort fetch service with an explicit failure state surfaced to the user
- render `jd_text` through the existing `<Markdown>` component
- blurb: first-paragraph fallback + URL-in-blurb migration on edit
- tests: fetch failure degrades to paste; markdown renders; blurb fallback

---

## Commit 3 — folder → opportunity auto-match

### The decision
**Store `external_folder_id` on the opportunity** and learn the mapping.

- note carries `external_folder_id` (already ingested, 53 of 81 notes have one)
- opportunity gains `external_folder_id`
- on sync: note's folder id matches an opportunity → **propose** attaching there
- no match → **propose a new opportunity**, prefilling company + POC parsed from
  the folder name (`{company} - {POC}`)
- folder **name** changes are absorbed: the id is the identity, the cached name
  refreshes. Same rule as notes (migration 0003)

Name matching was considered and rejected: it re-derives the answer every sync
and breaks on exactly the renames that happen as `tbd - X` becomes a real
company.

### Judgment call
**Propose, never auto-attach.** Consistent with attach/dismiss, and it keeps a
human in the loop for the step that is expensive to undo. An exact folder-id
match is high confidence and could auto-attach later — revisit once it has been
right 50 times in a row.

### Work
- migration `0006`: `opportunities.external_folder_id` + partial index
- capture the mapping when a note is attached (learn from the human's choice)
- sync result carries a suggested `opportunity_id` per inbox item
- Sync UI shows the suggestion with one-click accept
- tests: id match proposes correctly; rename does not break the mapping; no
  match proposes a new opportunity with company/POC prefilled

---

## Commit 4 (optional) — collapse heavy fields, load on demand

JD text and note bodies are large; `notes.transcript` reaches 80K chars. Today
`OpportunityOut` carries `jd_text` and the timeline carries full transcripts, so
every page load ships everything.

- collapse JD and long note bodies in the UI by default (accordion), same
  treatment the sync inbox already gives summaries
- consider omitting `jd_text` / `transcript` from list payloads and fetching by
  id on expand

**Do this last, and only if the pages feel slow.** It is a payload-shape change
touching the frozen contract; it is not blocking anything, and premature
optimisation on a localhost app with 44 rows is exactly what the project's own
conventions warn against. Measure first.

---

## Already decided — do not re-litigate

- **Extraction, not template parsing** — Granola rewrites what you type
  (`next_steps.md` §4c)
- **One role per opportunity**; companies hold company-level facts (§4d)
- **RAG deferred** — the working set fits in context; triggers are written down (§3)
- **No queue/worker yet** — the useful part is idempotent reprocessing and a
  processing-state column (§4)
- **LangGraph deferred** — structured output → tool use → agents, in that order

---

## Verification (every commit)

```bash
cd backend && uv run pytest -q && uv run ruff check
cd ../frontend && npm run build
```

`tests/test_opportunities.py` and `tests/test_timeline.py` carry pre-existing
`ruff format` diffs — do not reformat files you did not touch.

Migrations against the real database auto-dump first (`alembic/env.py`). A
manual dump before starting:

```bash
cd backend && uv run python -c "from app import dbsafety; print(dbsafety.dump('postgresql://dev:devpass@localhost:5435/job_copilot', label='manual'))"
```

---

## Suggested prompt for the new session

```
Building Phase A in job_copilot: the data plumbing before AI features.

Read requirements/phase_a_plan.md first — it's the build plan, decided and
measured. next_steps.md has the strategy behind it; CLAUDE.md has the stack,
invariants and the commit workflow.

Start with Commit 1, the companies table. Re-measure the DB before you begin
(the corpus moves daily), take a manual backup, and walk me through the TBD
handling before writing the migration — that's the part with teeth.

I'm a senior backend engineer, new to Applied AI; explain frontend choices a
bit more than backend ones. Commit locally after each step with an approved
message, never push.
```

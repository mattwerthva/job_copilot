# Job Search Tracker — Product Requirements (MVP)

> A personal job-search pipeline tracker: a Teal-quality opportunity database with
> a Granola-fed meeting/notes timeline. The app DB is the source of truth; the UI
> is the baseline manual writer, and ingest tools (Granola now; email + LLM later)
> are a progression of smarter writers into the same tables. AI copilot features
> come in a later phase (by merging in the sibling `job_copilot` POC).

- **Status:** historical — the MVP spec as written before the build (shipped as
  `v0.1.0`). Current state: [`ROADMAP.md`](./ROADMAP.md).
- **Audience:** a team of coding agents, working from a parallelizable breakdown into work packages (WP numbers below).
- **Author:** Matt Werth.

---

## 1. Problem & goals

**Today** Matt tracks opportunities manually in Teal (a resume tool used only as an
opportunity database) and, separately, tracks meetings/notes in Granola (folders
per opportunity, hand-typed tracker notes). The two never sync; every update is
double entry. Teal has no API.

**This app** replaces Teal for opportunity tracking and pulls Granola's recorded
meetings in read-only, so the per-opportunity "tracker note" becomes the app's
detail page instead of a hand-maintained Granola note.

### Goals (MVP)
1. One place to track opportunities through a pipeline, with a funnel overview and a filterable grid.
2. Create an opportunity from almost nothing and enrich it over time (recruiter-first reality).
3. A detail page that is the "tracker": facts + contacts + a unified activity timeline.
4. Read-only Granola ingest: pull recorded meetings, human-approve, attach to an opportunity.
5. Architecture that welcomes future writers (email, LLM extraction) and a future AI copilot with no redesign.

### Non-goals (MVP) — explicitly out of scope
- **Writing anything back to Granola** (folders, tracker notes, JD notes). Granola's
  public API is **read-only** — this direction is not built. Matt maintains Granola
  folders by hand to keep Granola's own AI useful in the interim.
- **Email integration / Gmail sync.** Emails are added manually via a form for MVP.
- **LLM features** — note interpretation, embeddings/RAG, action items, skill-gap
  analysis, bookmark triage recommendations. These arrive when `job_copilot` merges in.
- **Teal CSV import.** The export columns are clean and this is a cheap later win; start empty.
- **Automated bookmark triage.** Matt sifts inbound recruiter pings by hand and creates opportunities for the ones worth tracking.

---

## 2. Architecture principles (the load-bearing decisions)

1. **The DB is the single source of truth.** Not Teal, not Granola. Everything the
   app knows lives in Postgres.

2. **Granola is a read-only feed.** The app pulls meeting artifacts (notes,
   transcripts, AI summaries, folders) from Granola's public API and never writes
   back. This removes all sync-conflict complexity — data flows one direction.

3. **UI is the baseline writer; ingest tools are progressive writers — all through one
   service layer.** Every write (manual form, Granola ingester, future email sync,
   future LLM extractor) calls the *same* service functions; none touch SQL directly.
   A `source` column on written rows records provenance (`manual | granola | email |
   llm`), which buys dedup, safe re-ingest, and "where did this come from?" debugging.
   *(This generalizes the `job_copilot` "shared service layer, two callers" lesson to N callers.)*

4. **Create-with-nothing, enrich-over-time.** During a first recruiter call Matt
   often lacks company / JD / salary. Every field is nullable except a display label;
   the create form requires one field; everything is editable inline afterward.

5. **A meeting is a note with extra data.** Notes and meetings share one table
   (single-table inheritance): base = note; meeting = note + transcript + attendees +
   time + type. This same table is the future embedding/RAG source for the AI phase.

---

## 3. Users & core flows

Single user (Matt). No auth for MVP (localhost-only).

**Core loop:**
```
1. Recruiter pings (LinkedIn/email) → "Add Opportunity" → bookmark row.        [manual]
2. Schedule a screen → drag status to "applying" (auto-logged to timeline).    [manual]
3. Meeting happens → Calendar → Granola auto-records + transcribes.            [automatic, Granola]
4. Hit "Sync" → app pulls recent Granola meetings it hasn't seen →
   they land as UNASSIGNED notes in the Sync inbox.                            [app reads Granola]
5. Attach a meeting to an opportunity → it appears in that opp's timeline.     [human-in-the-loop]
6. Advance status, add ad-hoc notes / manual emails, repeat.                   [manual]
```

**Enrichment flow:** open any opportunity → inline-edit fields as details arrive
(company, JD text/URL, salary, add contacts).

---

## 4. Data model

Postgres 17 (pgvector image, so the AI phase can add a `documents` table later
without a new DB). **Status and other closed sets are app-layer enums (Python +
TS), stored as `TEXT` — never DB enums** (migration pain). All timestamps `TIMESTAMPTZ`.

### `opportunities`
The pipeline row. Almost everything nullable to support create-with-nothing.

| column | type | notes |
|---|---|---|
| id | SERIAL PK | |
| company | TEXT NOT NULL | the one required field; may be a placeholder e.g. "TBD — Jordan @ LinkedIn" |
| company_url | TEXT null | |
| job_title | TEXT null | |
| jd_url | TEXT null | link to the posting |
| jd_text | TEXT null | full JD body (future RAG source) |
| jd_blurb | TEXT null | short summary |
| salary | TEXT null | free text (ranges, "TBD", "$180k base") — not numeric |
| location | TEXT null | |
| work_mode | TEXT null | `remote \| hybrid \| onsite` (app enum) |
| excitement | INTEGER null | 1–5 |
| status | TEXT NOT NULL DEFAULT `'bookmark'` | app enum, see §5 |
| kind | TEXT NOT NULL DEFAULT `'pipeline'` | *(Amendment D)* app enum `OpportunityKind`: `pipeline \| reference`. `reference` rows hold non-role material (resume, skills, talking points) and are hidden from grid + funnel |
| source | TEXT null | how it came in: `recruiter \| inbound \| referral \| job_board` |
| primary_contact_id | INTEGER null | FK → contacts.id (the main/initial POC) |
| notes | TEXT null | opportunity-level free text |
| created_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |
| updated_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |

### `contacts`
1 primary POC + N others per opportunity.

| column | type | notes |
|---|---|---|
| id | SERIAL PK | |
| opportunity_id | INTEGER FK → opportunities ON DELETE CASCADE | |
| name | TEXT NOT NULL | |
| title | TEXT null | recruiter / hiring_manager / engineer / ... (free text) |
| email | TEXT null | |
| phone | TEXT null | |
| company | TEXT null | recruiting firm vs hiring company may differ |
| notes | TEXT null | |

### `notes` (notes **and** meetings — single-table inheritance)
The content store. `kind='note'` → meeting columns are null. This table is the
future embedding/RAG source.

| column | type | notes |
|---|---|---|
| id | SERIAL PK | |
| opportunity_id | INTEGER FK → opportunities ON DELETE CASCADE, **NULLABLE** | null = unassigned ingest inbox item |
| kind | TEXT NOT NULL | app enum: `note \| meeting` |
| contact_id | INTEGER FK → contacts, null | the POC for this note/meeting |
| title | TEXT null | |
| body | TEXT null | typed note content / summary body |
| ai_summary | TEXT null | Granola's AI summary now; our LLM later |
| occurred_at | TIMESTAMPTZ null | meeting time, or the note's date |
| **meeting-only ↓** | | null when kind='note' |
| meeting_type | TEXT null | app enum: `in_person \| zoom \| teams \| phone \| other` |
| attendees | JSONB null | `[{name, email}]` off the invite |
| transcript | TEXT null | |
| **provenance ↓** | | |
| source | TEXT NOT NULL DEFAULT `'manual'` | `manual \| granola \| email \| llm` |
| external_id | TEXT null | e.g. Granola document id (dedup key) |
| source_updated_at | TIMESTAMPTZ null | powers new / updated / up-to-date |
| sync_status | TEXT null DEFAULT `'up_to_date'` | *(WP1.4)* persisted inbox badge; app enum `SyncStatus` |
| **ingest cache ↓** | | *(Amendment C)* written by ingest, display-only |
| external_folder_id | TEXT null | leaf folder at the source (`fol_…`) — the identity |
| external_folder_name | TEXT null | that folder's label at last sync — a cache, never a key |
| web_url | TEXT null | deep link back to the source note |
| created_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |
| updated_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |

- **Dedup:** unique on `(source, external_id)` where `external_id` is not null.
- **Sync inbox** = `SELECT * FROM notes WHERE opportunity_id IS NULL AND source='granola'`.

### `emails` (manual for MVP)
Rides the same provenance + timeline pattern; separate table because email
integration is a real later feature with different shape.

| column | type | notes |
|---|---|---|
| id | SERIAL PK | |
| opportunity_id | INTEGER FK → opportunities ON DELETE CASCADE, null | |
| contact_id | INTEGER FK → contacts, null | |
| from_addr | TEXT null | |
| subject | TEXT null | |
| body | TEXT null | |
| notes | TEXT null | ad-hoc notes *about* the email (Matt's annotation) |
| occurred_at | TIMESTAMPTZ null | email date |
| source | TEXT NOT NULL DEFAULT `'manual'` | `manual \| gmail` (future) |
| external_id | TEXT null | future message-id dedup |
| created_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |

### `status_changes` (auto-logged history)
Thin append-only audit; feeds the timeline.

| column | type | notes |
|---|---|---|
| id | SERIAL PK | |
| opportunity_id | INTEGER FK → opportunities ON DELETE CASCADE | |
| from_status | TEXT null | null on first set |
| to_status | TEXT NOT NULL | |
| changed_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |

### The activity timeline
Not a table — an API-computed merge of `notes` + `emails` + `status_changes` for one
opportunity, ordered by effective date (`occurred_at` / `changed_at` / `created_at`),
returned as a discriminated union the detail page renders as one feed.

---

## 5. Status enum & funnel

App-layer enum (Python `StrEnum` + TS union), stored as TEXT. Proposed set (from
the brain dump, lightly organized):

**Pipeline (shown as funnel columns, in order):**
`bookmark → applying → applied → interviewing → no_response`

**Terminal / parked (collapsed by default in the grid):**
`negotiating`, `on_hold`, `not_interested`, `recruiter_looking`, `not_selected`, `archived`

*`no_response` and `negotiating` swapped sides on 2026-09-16: stalled is not
finished, and `negotiating` had never held a row — see
[`010_no_response_column.md`](./010_no_response_column.md).*

- Funnel bar across the top shows counts per pipeline status (+ a collapsed "other" bucket for terminal/parked).
- Grid default: all opportunities **except** terminal/parked.
- Clicking a funnel segment filters the grid to that status.
- Status set lives in one shared module (backend + frontend mirror it); adding/renaming is a one-file change.

---

## 6. API surface (FastAPI, `/api` prefix)

REST, JSON, typed Pydantic in/out. One `services.py` layer behind every route.

```
GET    /api/health                          → stack + db + granola-config status
GET    /api/opportunities                   → list; ?status= filter, ?include_terminal=
POST   /api/opportunities                   → create (company required, rest optional)
GET    /api/opportunities/{id}              → opportunity + contacts + timeline
PATCH  /api/opportunities/{id}              → partial update (inline edits); status change auto-logs
DELETE /api/opportunities/{id}              → cascade

POST   /api/opportunities/{id}/contacts     → add contact
PATCH  /api/contacts/{id}                   → edit
DELETE /api/contacts/{id}

POST   /api/opportunities/{id}/notes        → add manual note or meeting
PATCH  /api/notes/{id}                      → edit / attach (set opportunity_id) / detach
DELETE /api/notes/{id}

POST   /api/opportunities/{id}/emails       → add manual email
PATCH  /api/emails/{id}
DELETE /api/emails/{id}

GET    /api/funnel                          → counts per status

# Granola (read-only)
POST   /api/granola/sync                    → pull recent meetings; upsert unassigned notes; returns per-item {new|update_available|up_to_date}
GET    /api/granola/inbox                   → unassigned granola notes (notes WHERE opportunity_id IS NULL AND source='granola')
POST   /api/notes/{id}/attach               → set opportunity_id (+ optional new-opportunity create)
POST   /api/notes/{id}/dismiss              → mark ignored so it stops appearing in the inbox
```

---

## 7. Screens (Vite + React 19 + TS + Tailwind v4 + TanStack Query)

**A. Pipeline (home)**
- **Funnel bar** across the top: per-status counts; click to filter.
- **Grid** of opportunities (company, title, status, salary, excitement, primary contact, updated). Terminal/parked hidden unless funnel "other" selected.
- **"Add Opportunity"** button → minimal create form (company required; everything else optional).
- Inline status change from the grid (dropdown or drag), which auto-logs.

**B. Opportunity detail (the "tracker")**
- Header: company, title, status, salary, excitement, links (company_url, jd_url) — all inline-editable.
- **JD** panel: jd_blurb + jd_text (app owns the JD).
- **Contacts** panel: primary + others; add/edit.
- **Activity timeline**: merged notes + meetings + emails + status changes, newest first. Add-note and add-email actions here.

**C. Sync (Granola)**
- **"Sync now"** button → runs `/api/granola/sync`.
- Inbox list of unassigned Granola meetings, each tagged **New / Update available / Up to date**, with an "Attach to opportunity" picker (or "Create new opportunity from this") and "Dismiss".

Frontend calls go through `frontend/src/lib/api.ts`; dev proxy sends `/api/*` → backend.

---

## 8. Granola integration (read-only)

- **Auth:** workspace API key prefixed `grn_`, from `backend/.env` (`GRANOLA_API_KEY`), never committed. Base: `https://public-api.granola.ai/v1`.
- **Pull model:** on-demand (a "Sync now" button; optional interval later). No webhooks — the read API doesn't push.
- **Cursor:** store `last_synced_at`; request notes updated since then. The stored
  value is the newest `updated_at` actually received minus a small overlap — never
  the local clock (which is a different clock than the one those stamps come from,
  so a forward-only cursor silently strands anything behind it). A run that returns
  nothing leaves the cursor where it is.
- **Lookback dial:** "Sync now" takes `lookback` — `since_last_sync` (default) |
  `7d` | `90d` | `everything`. A fixed lookback *is* a cursor with a larger overlap,
  so the overlap is exposed as the knob rather than hidden behind a boolean.
  `everything` drops the filter entirely and is the recovery path; reaching too far
  back is always safe (the upsert is idempotent and never un-attaches or
  un-dismisses).
- **Categorization on sync** (per pulled item): not in DB → **New**; in DB but Granola `source_updated_at` is newer → **Updated**; else **Up to date**.
- **Update semantics — column ownership.** On a newer stamp the ingest upsert
  refreshes what the source produced (`title`, `ai_summary`, `occurred_at`,
  `attendees`, `transcript`, `source_updated_at`, folder cache, `web_url`) and never
  touches what the human owns (`opportunity_id`, `dismissed_at`, `contact_id`,
  `kind`). The badge is self-resolving: the refresh advances the stored stamp, so
  the next sync reports Up to date. *(Supersedes the MVP "badge only, never
  overwrite" rule — detection worked, the write was simply missing, which left the
  badge stuck on forever.)*
- **`force_refresh`:** rewrites the source-owned columns even when nothing upstream
  changed. Needed because the stamp gate cannot see *our own* schema growing — when
  we begin ingesting a field we previously dropped, every stored row is stale in a
  way `source_updated_at` cannot express. Orthogonal to the dial: the dial chooses
  *which notes to fetch*, this chooses *whether to rewrite what we hold*.
- **Content ingested:** `summary_markdown` → `ai_summary` (preferred over
  `summary_text`, which is the same content with the markup stripped); transcript
  segments → `transcript`, rendered as merged `Me:`/`Them:` turns with timestamps
  dropped. **There is no raw user-typed text in the API** (verified 2026-08-15), so
  `body` stays NULL on Granola rows — re-check if the payload ever grows one.
- **Folders are a hint, never an attachment.** Only the **leaf** folder is cached
  (`{company} - {POC}`); the funnel-level parent is ignored because
  `opportunities.status` owns pipeline stage. Identity is the folder **id** — the
  name is a display cache, so a rename upstream is a non-event. Not every note has
  a folder, and attaching stays a human decision.
- **Dedup:** `(source='granola', external_id=<granola doc id>)`.
- **Latency caveat:** the API only returns notes that already have a generated
  summary + transcript, so a just-ended meeting won't appear until Granola finishes
  processing. On-demand sync absorbs this; don't design for "instant."
- **~~⚠️ Spike required~~ — resolved.** Hand-typed notes *are* returned and carry
  full summaries; they ingest identically to recorded meetings. See §11.

---

## 9. Tech stack & conventions

Cloned from `react_boiler`, matching the sibling POCs.

- **Frontend:** Vite + React 19 + TypeScript + Tailwind v4 + TanStack Query. Node 22 (`.nvmrc`).
- **Backend:** FastAPI + `uv`, Python 3.13; typed Pydantic models; routers under `app/routers/`; settings in `app/config.py` (pydantic-settings).
- **DB:** local Postgres via Docker (pgvector/pgvector:pg17). Bring up with an explicit project name: `docker compose -p job_copilot up -d`.
- **Ports (chosen to coexist with the other stacks — job_copilot 8001/5174/5434, pm 5432/5433):**
  - Backend: **8002**
  - Frontend dev: **5175**
  - Postgres host port: **5435** (container 5432)
- **Secrets:** `backend/.env` (never committed): `DATABASE_URL`, `GRANOLA_API_KEY`. `.env.example` documents them.
- **No AI deps in MVP** — no Anthropic/Voyage packages yet; added in the AI-merge phase.

---

## 10. Roadmap beyond MVP

- **Phase 2 — smarter ingest:**
  - ✅ *done* — Granola note-update reconciliation (the ingest upsert applies
    upstream changes under the column-ownership split, §8).
  - ✅ *done, half* — the folder association hint: the leaf folder is now ingested
    and stored. **The suggestion itself is not built.** Leaf names are literally
    `{company} - {POC}`, the same shape as the Add-Opportunity form, so matching
    them to existing opportunities is the cheapest remaining win on this list.
  - ⬜ attendee-email → opportunity auto-suggest.
  - ⬜ Teal CSV import.
- **Phase 3 — email:** Gmail integration (the `emails` table already fits); detect new-opportunity emails → suggested bookmarks.
- **Phase 4 — AI copilot (merge `job_copilot`):** embed the `notes`/`jd_text` content into a `documents` table (pgvector), RAG + tool-use agent over the pipeline, action items, skill-gap analysis, bookmark-triage recommendations.

---

## 11. Open questions / spikes

1. ✅ **[SPIKE-1] — RESOLVED (2026-08-07), partly WRONG, corrected 2026-08-15.**
   Hand-typed notes *are* returned and carry full summaries, so ad-hoc ingest is
   real. But the spike also concluded transcripts are never exposed
   (`/notes/{id}/transcript` → 404) and that conclusion was **wrong** — it returns
   200, and `?include=transcript` embeds them inline. `notes.transcript` sat empty
   for weeks because of it. See the SUPERSEDED banner in
   `001_spike_findings_granola.md`. *Lesson: a negative API finding deserves a re-probe
   before it becomes a design constraint.*
2. ✅ **[SPIKE-2] — RESOLVED (2026-08-07), one correction 2026-08-15.** Endpoints,
   `page_size`, `updated_after`, and the `{hasMore, cursor}` envelope all confirmed.
   Correction: `folder_membership` is **not** ordered `[leaf, ...ancestors]` — both
   orders occur, so the leaf must be derived structurally (the entry no other entry
   claims as its parent).
3. **Funnel "other" bucket** — one collapsed bucket, or show terminal statuses individually behind a toggle? (Default: one bucket.)
4. **Attach → create-new-opportunity** — how much can we prefill from a Granola
   meeting (title, attendees → contact)? Cheap win; confirm fields available post SPIKE-1/2.

---

## 12. Amendments / Change Log

Post-freeze decisions. **Each amendment names the section(s) it changes and
records *why*.**

*Policy change (2026-08-15):* this log originally said the numbered sections were
"left intact for history". That was abandoned in practice — §8 was edited inline
during the sync fixes before anyone noticed the rule — and on reflection it was
the wrong rule. An append-only PRD means §4's data model silently omits real
columns, and a document that is wrong at a glance stops being read, which makes
its amendment log worthless too. **The numbered sections are now kept current;
the amendments hold the reasoning and the history of the change.** Sections
altered after the freeze carry a marker pointing at their amendment.

The as-built reference is `README.md`, not this file — this one is *why*, that
one is *how to run it*. Deliberately not duplicated.

### Amendment A — Every opportunity is associated with a primary POC (2026-08-09)

*Amends §2.4, §3, §4 (contacts), §6 (contacts endpoints).*

- **Contacts are reusable people (many-to-many).** Previously a contact was a
  child of one opportunity (`contacts.opportunity_id`). Now `contacts` is a table
  of people and a new join table `opportunity_contacts` links opportunities to
  contacts many-to-many. Rationale: a recruiter fronts multiple opportunities,
  and `company` is often a placeholder ("TBD", "LinkedIn") when a POC is first
  known — the POC is the stable anchor.
- **Create resolves a POC by name.** `POST /api/opportunities` accepts a
  convenience field `poc_name` (not a column). The service resolves it via
  `find_or_create_contact` (case-insensitive: reuse an existing person, else
  create), links it, and sets it primary. The same seam is intended for the
  Granola note→opportunity flow (§11 Q4) and future AI extraction.
- **"Required" lives in the UI + service, not the API model.** The Add-Opportunity
  form requires a POC; `OpportunityCreate.poc_name` stays optional so programmatic
  / AI ingest can defer it — preserving the §2.4 "create with nothing, enrich over
  time" principle. (A hard-required field would force AI ingestion to invent POCs.)
- **Set-primary is opportunity-scoped:** via `PATCH /api/opportunities/{id}`
  (`primary_contact_id`), not on the contact. New `GET /api/contacts` backs the
  POC typeahead. `ContactOut` no longer carries `opportunity_id`.

### Amendment B — Alembic migrations adopted (2026-08-09)

*Amends §4 (schema management).*

- Schema changes now go through **Alembic** (`backend/alembic/`), run with
  `cd backend && uv run alembic upgrade head`. Revision 0001 is a baseline
  snapshot of the pre-Alembic `schema.sql`; 0002 is Amendment A's contacts→M-M
  change. `app/apply_schema.py` is superseded; `schema.sql` is frozen as the
  0001 baseline. No SQLAlchemy ORM → migrations are hand-written raw SQL
  (autogenerate is intentionally not used).
- *(2026-08-13)* `app/apply_schema.py` has now been **deleted** rather than merely
  superseded — leaving it runnable was a live trap: it built a database missing
  every post-0001 migration and with no `alembic_version` row. `python -m app.seed
  --reset` is the clean-rebuild path.

### Amendment C — Granola ingest is content-complete (2026-08-13 → 2026-08-15)

*Amends §4 (`notes`), §8 (Granola integration), §10 (Phase 2), §11 (spikes).*

Four defects and two missed capabilities, found while chasing "Sync now only
finds one note at a time". Full diagnosis in `requirements/002_granola_sync_fix.md`;
corrected API facts in `requirements/001_spike_findings_granola.md`.

**The cursor was measured on the wrong clock.** `sync_state.last_synced_at` was
set from local wall-clock at run start and compared against Granola's
server-side `updated_at` — a one-way ratchet that permanently stranded anything
behind it. Combined with a cursor `seed.py` planted before the workspace had
ever been read, ~43 of 57 notes were unreachable. It is now derived from the
newest `updated_at` actually received, minus a small overlap, and a run that
returns nothing leaves it alone. **Never build a cursor on a clock you don't
own.**

**A lookback dial replaces `force_full`.** A fixed lookback *is* a
high-water-mark cursor with a larger overlap, so the overlap became the knob:
`since_last_sync | 7d | 90d | everything`. This also gave recovery a path
through the UI instead of a hidden boolean.

**Updates are now applied, not just badged.** The upsert was `ON CONFLICT DO
NOTHING`, so detection worked while the write never happened — and because the
stored stamp never advanced, the badge re-fired forever with no resolve path.
Refreshing is governed by a **column-ownership split**: the source owns the
content it produced, the human owns `opportunity_id` / `dismissed_at` /
`contact_id` / `kind`, and a re-sync can never detach or un-dismiss anything.

**`force_refresh` exists because the stamp gate cannot see our own schema
growing.** When we start ingesting a field we previously dropped, every stored
row is stale in a way `source_updated_at` cannot express — Granola's copy never
changed; ours simply never had the data. This will recur every time Phase 4 adds
a derived field.

**Transcripts and folders are ingested.** Both were available all along;
SPIKE-1 recorded a 404 that returns 200 today, and that single wrong negative
kept `notes.transcript` empty for weeks. Transcripts store as merged
`Me:`/`Them:` turns — the Phase 4 RAG source wants turn-level paragraphs, not
utterance fragments. Folders cache the **leaf** by **id**, never by name:
renaming a folder is routine as an opportunity firms up, and keying on a mutable
label would silently orphan every association — the same lesson as the cursor.

**Recorded negative result:** the API exposes no raw user-typed text, only
Granola's AI output, so `notes.body` stays NULL on Granola rows. True as of
2026-08-15; worth re-checking rather than treating as permanent — which is
exactly the mistake SPIKE-1 made about transcripts.

### Amendment D — opportunities gain a `kind`; the user's own data is ingested (2026-08-18)

*Amends §4 (`opportunities`), §8, §10.*

The user's resume variants, a skills-and-gaps document and tech-project talking
points now arrive through the **same Granola ingest path as everything else**,
filed under a dedicated folder. No new form, no double entry — the pipeline
built for meetings turned out to carry profile documents unchanged.

That produced a row the machinery fits but the semantics do not: it wants notes
on a timeline, yet it is not a role, has no pipeline stage, and would be counted
in the funnel and ranked as a live job by the first feature that reasons over
"my opportunities".

**`opportunities.kind` (`pipeline` | `reference`)** separates the two without a
second table, mirroring `notes.kind` (§2.5). `status` on a reference row is
simply unused, exactly as meeting-only columns are unused when `kind='note'`.
Reference rows are hidden from the grid and funnel but remain in the attach
picker — filing profile notes there is the point.

Rejected: a `background_data` *status*, which would have needed no migration.
Status answers "how far along is this?", meaningless for a resume; overloading
it leaves every future reader of `status` needing to remember that one value
isn't really a status, and reference rows would still be returned by "list all
opportunities".

Setting `kind` is a normal `PATCH` from the detail page. **One-off data fixes go
through the service layer, never hand-run SQL** — and never into a migration:
migrations carry structural changes and *derivable* backfills (0002's contact
backfill qualifies), not statements that match one person's data.

**Two API facts recorded here because they shape the AI phase:**

- Granola **rewrites what you type**; only its interpretation is exposed. A
  fixed-format "template note" cannot be parsed reliably — use LLM extraction
  over the summary instead. Pasted markdown survives far better than typed
  prose, but that is a tendency, not a contract.
- Notes that were **never recorded are not exposed at all**. Triggering a
  recording in Granola makes them sync.

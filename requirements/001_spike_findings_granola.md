# SPIKE-1 / SPIKE-2 findings — Granola public API (read-only)

> ## ⚠️ SUPERSEDED IN PLACES — re-probed 2026-08-15
>
> This document is dated **2026-08-07**. A second live audit on **2026-08-15**
> (same key, GET only) contradicts it on two points. Where they disagree, the
> 2026-08-15 findings below win.
>
> ### 1. Transcripts ARE exposed. (This doc says they never are.)
>
> `GET /notes/{id}/transcript` returns **200**, not 404. So does
> `GET /notes/{id}?include=transcript`, which embeds the segments inline at no
> extra request. Every note sampled had real transcript content. The original
> conclusion — "`notes.transcript` should simply stay `NULL` for all
> Granola-sourced rows" — is wrong and is the reason that column sat empty.
>
> Segment shape:
> ```json
> {"text": "Hey Matt, how are you?",
>  "start_time": "2026-08-14T18:30:39.312Z",
>  "end_time": "2026-08-14T18:30:40.112Z",
>  "speaker": {"source": "microphone", "attribution": "me"}}
> ```
> `speaker` carries **no names** — only `attribution` (`me` | `them`) and
> `source` (`microphone` | `speaker`). Renderable as `Me:` / `Them:`, nothing finer.
>
> **The dedicated endpoint pages at 50 segments.** It returns the same
> `{hasMore, cursor}` envelope as `GET /notes`, so it is complete *only if you
> follow the cursor*:
>
> | note | `?include=transcript` | `/transcript` (first page) |
> |---|---|---|
> | `not_LciwhQP7YQAnhx` | 185 | 50 + `hasMore: true` |
> | `not_BNnVNTnVG0jNdl` | 94 | 50 + `hasMore: true` |
>
> Inline is preferred: one request, no paging. The dedicated endpoint is the
> fallback for `413 TRANSCRIPT_TOO_LARGE`, and **must** be paged.
>
> ### 2. `folder_membership` ordering is NOT leaf-first.
>
> Sampled live, the leaf appears at either end:
> ```
> not_BNnVNTnVG0jNdl: [0] 'Jobs Active' (root)  [1] 'Northwind - Riley Chen'
> not_2pdq14maqzaWdi: [0] 'Initech - Dana Whitfield'   [1] 'Jobs Not Selected' (root)
> ```
> Never key on array position. The leaf is **the entry that no other entry names
> as its `parent_folder_id`**. Each entry carries `id`, `name`, `parent_folder_id`.
>
> ### 3. Full top-level field set, `GET /notes/{id}`
> ```
> attendees, calendar_event, created_at, folder_membership, id, object, owner,
> space_membership, summary_markdown, summary_text, title, transcript,
> updated_at, web_url
> ```
> - **No raw user-typed text.** There is no field carrying what the human typed
>   in Granola — only Granola's AI output. `notes.body` therefore stays NULL for
>   Granola rows. *This is a finding as of 2026-08-15, not a permanent law —
>   worth re-checking when the API adds fields.*
> - `summary_markdown` and `summary_text` are the same content; the latter is
>   the former with markdown stripped. Prefer `summary_markdown` — it keeps
>   headings and bullets, which helps display and future RAG chunking.
> - `web_url` (`https://notes.granola.ai/d/<uuid>`) deep-links to the note.
> - `space_membership` was `[]` on every note sampled.

Status: **live-verified**. A real `grn_`-prefixed workspace key from `backend/.env`
was reachable and all findings below are from live GET calls against
`https://public-api.granola.ai/v1`, run on 2026-08-07. This is a throwaway
investigation per the task; no production code was written. All calls were
`GET` only — nothing was written back to Granola.

Redacted sample payloads are captured in:
- `backend/tests/fixtures/granola_list.json` — `GET /notes` (list envelope)
- `backend/tests/fixtures/granola_get.json` — `GET /notes/{id}` for a note with
  **no** `calendar_event` (the SPIKE-1 case) — still carries a full summary
- `backend/tests/fixtures/granola_folders.json` — `GET /folders` (bonus, not
  one of the two required deliverables, but directly answers the folder-shape
  question)
- `backend/tests/fixtures/granola_get_meeting.json` — `GET /notes/{id}` for a
  note **with** a `calendar_event`, for contrast (bonus)

Names, emails, phone numbers, and long transcript/summary bodies in all fixture
files are redacted or truncated. IDs, timestamps, and the cursor token are real
(harmless) values from the live capture — they carry no personal information
and are exactly what a real API response looks like structurally.

---

## SPIKE-1: Do hand-typed (transcript-less) notes appear, and do they carry a summary?

**Answer: YES**, with one important nuance.

- Notes with `calendar_event: null` (no calendar invite — e.g. titles like
  "Acme Corp Tracker", ad-hoc phone calls) **do** appear in both `GET /notes`
  (list) and `GET /notes/{id}` (detail).
- Every one of those notes carried a full `summary_text` and `summary_markdown`
  — same shape as calendar-scheduled meetings.
- So: **the ad-hoc/typed-note ingest path is real for MVP.** `opportunity_id
  IS NULL` unassigned-inbox notes sourced this way will have usable body/summary
  content, not empty stubs.

**Nuance — the `transcript` field itself was `null` on every single document we
fetched (57/57), including ones with a `calendar_event` and clear evidence of
a live recording** (their `summary_markdown` ends with a "Chat with meeting
transcript" link pointing at `https://notes.granola.ai/t/<uuid>`, implying a
transcript exists inside Granola's product, just not exposed through this
field on this endpoint). We could not find another endpoint that returns the
raw transcript text (tried `/notes/{id}/transcript` → 404, `/notes/{id}/panels`
→ 404). So:

- **This spike does not distinguish "truly hand-typed, zero audio" notes from
  "recorded without a calendar invite" notes** — both look identical from the
  API's point of view (`calendar_event: null`, `transcript: null`, populated
  summary). Given the workspace we tested against, we could not find a single
  note that we could be *certain* was typed with zero live-recording session;
  Granola appears to treat almost everything as a recording session (even
  ad-hoc phone calls without a calendar invite). Only one outlier note ("Test
  invite record", an old onboarding artifact) lacked the trailing transcript
  link in its summary — everything else had it.
- **Practical implication for WP1.4:** don't try to special-case "hand-typed"
  vs "recorded" notes by inspecting `calendar_event` — from the API's
  perspective, notes without a calendar_event are still full first-class notes
  with a summary, and should ingest the same way as calendar-scheduled ones.
  `notes.transcript` should simply stay `NULL` for all Granola-sourced rows
  for now (the public API does not expose transcript text to us at all, on any
  note type) — only `notes.ai_summary` (from `summary_text`/`summary_markdown`)
  is populated from Granola.

---

## SPIKE-2: exact endpoints, pagination, folder shape, `updated_at` field name

### Endpoints (confirmed by live call; base `https://public-api.granola.ai/v1`)

| Method | Path | Result |
|---|---|---|
| GET | `/notes` | 200 — list, paginated |
| GET | `/notes/{id}` | 200 — full document |
| GET | `/folders` | 200 — list, paginated |
| GET | `/documents` | **404** — not a real path; the resource is called "notes", not "documents" |
| GET | `/notes/{id}/transcript` | 404 — not a real path |
| GET | `/notes/{id}/panels` | 404 — not a real path |
| GET | `/folders/{id}` | 404 — no single-folder-fetch endpoint found |
| GET | `/folders/{id}/notes` | 404 — no folder-scoped notes endpoint found |
| GET | `/workspaces`, `/me` | 404 — not real paths |

**This is a real, important correction to `app/granola_client.py`'s docstring**,
which names the concept "documents" (`list_documents`, `get_document`) — the
actual Granola resource/path is **`notes`**, not `documents`. The frozen
function *names* in `granola_client.py` don't need to change (they're the
contract), but their internal implementation must call `/notes` and
`/notes/{id}`, not `/documents`. Flagging this rather than editing the frozen
file, per the rules for this task.

### Auth

`Authorization: Bearer <GRANOLA_API_KEY>` — confirmed exactly as the PRD/docstring
state. A `grn_...` key with no `Bearer ` prefix, or a wrong path, returns a
structured JSON error body (`{"error": ..., "message": ...}` on 404s from bad
paths; `{"code", "message", "requestId", "timestamp"}` on 404s from bad
sub-resources — the error shape is not fully consistent across endpoints, but
in both cases it's valid JSON with an HTTP error status, never an HTML page or
a hang).

### Pagination

Cursor-based, **not** offset/page-number:

- Every list response (`/notes`, `/folders`) has the envelope
  `{ "notes": [...], "hasMore": <bool>, "cursor": <string|null> }`
  (or `"folders"` instead of `"notes"`).
- `cursor` is an opaque, base64-encoded JSON blob (decodes to something like
  `{"created_at": "...", "last_doc_id": "..."}` for notes, `{"name": ...,
  "id": ...}` for folders) — **treat it as opaque**, just round-trip it.
- To get the next page: `GET /notes?cursor=<cursor-from-previous-response>`.
  Verified this returns a disjoint next page (no overlap with page 1) and
  `cursor: null` / `hasMore: false` on the last page.
- **Page size param name is `page_size`, not `limit`.** Confirmed by testing:
  `?page_size=3` returned exactly 3 items; `?limit=3` and `?per_page=3` were
  both silently ignored (returned the default page of 10). **This is a
  correction to `granola_client.py`'s `list_documents(limit: int = 100)`
  parameter** — the function's Python parameter name is frozen and fine to
  keep as `limit`, but its internal HTTP call must send `page_size` as the
  actual query param.
- Default page size (no param) is **10**.

### Incremental sync / cursor field

- The list endpoint accepts `?updated_after=<ISO8601 timestamp>` and this
  **really filters** — verified with a boundary test: querying
  `updated_after=<a known note's exact updated_at>` excluded that note itself
  and returned only notes with a strictly later `updated_at` (i.e. the
  comparison is exclusive, which is exactly what you want for a sync cursor —
  no re-fetching the boundary item forever).
- `?since=<timestamp>` was tried too and was **silently ignored** (returned the
  full unfiltered list) — **`updated_after` is the correct/only working param
  name**, not `since`.
- **The exact field name for "when this note last changed" is `updated_at`**
  (ISO 8601 with a literal `Z` suffix, e.g. `"2026-08-07T21:45:32.015Z"`),
  present on both the list-envelope item and the full detail document. This is
  what `services/granola.py`'s docstring calls Granola's `updated_at` for the
  `source_updated_at` column and the New/Update-available/Up-to-date
  categorization — confirmed correct as named.
- There's also a `created_at` field, same format, not useful as a sync cursor
  (an edit to an old note doesn't change `created_at`).

**Recommended sync-cursor query:** `GET /notes?updated_after=<last_synced_at>`,
paginate via `cursor` until `hasMore: false`.

**Recommended dedup key:** the note's `id` field (format `not_<opaque>`,
e.g. `not_MKJLjmRe6qNNcB`) → store as `notes.external_id` with
`notes.source='granola'`, matching the PRD's existing `(source, external_id)`
unique constraint. Confirmed stable across repeated fetches of the same note.

### Folder representation

- `GET /folders` returns a **flat list** (not a tree) of
  `{ object: "folder", id, name, parent_folder_id, space_id }`.
- Hierarchy is expressed via `parent_folder_id` pointing at another folder's
  `id` (or `null` for a top-level folder) — the client would need to build the
  tree itself if it wants breadcrumbs.
- `space_id` was `null` on every folder in this workspace (a "spaces"
  multi-tenant feature that isn't in use here) — can't confirm its shape when
  populated.
- **Folders have no `updated_at`/`created_at` field at all.**
- **Note-to-folder association is only exposed via the note detail endpoint**
  (`GET /notes/{id}` → `folder_membership: [folder, folder, ...]`, an array of
  full folder objects, typically the leaf folder plus its ancestor(s)) — there
  is **no folder-scoped notes-listing endpoint** and the `folder_id` query
  param on `/notes` is silently ignored (tested; returned the unfiltered
  list). If WP1.4 wants a folder-name ingest hint, it must fetch the full note
  and read `folder_membership`, not filter the list by folder.

### Other fields on the full note document (`GET /notes/{id}`)

Confirmed shape (see `granola_get.json` for the exact real response):

```
id, object, title, web_url, owner{name,email}, created_at, updated_at,
calendar_event (null | {event_title, invitees[], organiser, calendar_event_id,
  scheduled_start_time, scheduled_end_time}),
attendees[{name?, email}], folder_membership[folder...], space_membership[],
transcript (always null in our testing), summary_text, summary_markdown
```

- `attendees` is the best source for `notes.attendees` JSONB (PRD schema) —
  shape already matches `[{name, email}]` (name sometimes absent).
- `calendar_event.scheduled_start_time` (ISO 8601 with timezone offset, e.g.
  `"2026-08-04T12:00:00-04:00"`) is the best candidate for `notes.occurred_at`
  when present; falls back to `created_at` when `calendar_event` is null.
- `web_url` is a good candidate for a "view in Granola" link if the UI wants
  one later (not in the current PRD schema, noted for awareness only).

### Latency / behavior caveats observed

- Single-call latency was small (~0.4s) for a `page_size=1` request; no
  rate-limit headers were present in the response (`server: awselb/2.0`, no
  `X-RateLimit-*`), so we have no visibility into a Granola rate limit —
  budget conservatively (small batches, don't hammer it in a tight loop).
- Consistent with PRD §8's caveat: we did not test the "just-ended meeting"
  timing case directly (nothing was actively recording during this spike), so
  the exact delay before a new meeting's summary appears remains unverified —
  only the documented behavior (notes appear once summary generation is done)
  could be confirmed structurally, not timed.
- The `/documents` 404 and the ignored `limit`/`since`/`folder_id` params are
  all **silent** — they don't error, they just don't do what you'd guess from
  naming. This is a real footgun: a naive integration using `limit=` or
  `since=` would silently sync the wrong/whole dataset. WP1.4 must use
  `page_size=` and `updated_after=` exactly.

---

## Summary for WP1.4

- **List:** `GET /notes?updated_after=<cursor>&page_size=<n>&cursor=<opaque>`
- **Get:** `GET /notes/{id}`
- **Sync cursor field:** `updated_at` (ISO 8601, `Z` suffix)
- **Dedup key:** `id` (`not_...`) → `notes.external_id`
- **Pagination:** opaque `cursor` string + `hasMore` boolean; round-trip only
- **Folders:** flat list with `parent_folder_id`; per-note association only via
  `folder_membership` on the detail call, no folder-scoped list endpoint
- **SPIKE-1: hand-typed/ad-hoc notes appear and carry summaries — YES**, ingest
  them the same way as calendar-scheduled meetings; do not special-case them.
  `transcript` will be `NULL` for all Granola-sourced rows regardless of note
  type — the public API never returned it in this workspace.

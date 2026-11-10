# Granola integration

How the read-only Granola sync behaves, verified against the live API. Moved
out of the README on 2026-11-09; the content is unchanged apart from headings.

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
| Raw typed notes | `private_notes_markdown` (fallback `private_notes_text`) → `notes.body`. Not exposed when this was first written (2026-08-15); the payload has carried it since 2026-09-14 |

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
are dropped. Both choices target the retrieval corpus (Phase C): an embedding of `"Yeah."`
carries no signal, and `occurred_at` already anchors the meeting in time. Speaker
labels are only `Me` / `Them` — the API's `speaker` object carries attribution, not
names.

## Known limitations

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


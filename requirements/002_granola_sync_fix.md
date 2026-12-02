# Granola sync — diagnosis & fix plan

**Status:** done 2026-08-13 (`d2b3584`, `9c0fb85`). Kept as the diagnosis record.
**Investigated:** 2026-08-13, against the live workspace with the real `grn_` key.

Symptom that started this: "Sync now" surfaces roughly one note at a time, then
returns 0 for a while, then another one appears. Suspected rate limiting.

**It is not rate limiting.** Two stacked bugs in our own sync logic, plus two
enrichment opportunities the original spike missed.

---

## 1. Evidence (live probe, read-only GETs)

Measured against `https://public-api.granola.ai/v1` on 2026-08-13:

| Probe | Result |
|---|---|
| Total notes in workspace | **57** (2 pages, `page_size=30`) |
| Notes with `updated_after` = now−30d | **48** |
| Notes with `updated_after` = now−7d | 7 |
| Real Granola notes in our DB | **5** (+2 seed fixtures) |
| N+1 detail loop: 48 sequential `GET /notes/{id}` | **48/48 → 200**, 15.3s, 3.1 req/s, **zero 429s** |
| `page_size=100` | 400 `VALIDATION_ERROR` — max is 30 |
| Rate-limit response headers | **none** (no `X-RateLimit-*`, no `Retry-After`) |

`updated_after` filters correctly, pagination terminates correctly, `hasMore` /
`cursor` behave. **The API is fine.** ~43 notes are missing from our DB.

### Documented rate limits (docs.granola.ai/introduction)

| | |
|---|---|
| Burst | 25 requests / 5 seconds |
| Sustained | 5 req/s (300/min) |
| On exceed | `429 Too Many Requests` |
| Headers | none documented |

Our sync runs at ~3.1 req/s ≈ 15.5 per 5s window — about 60% of the burst budget.
Safe today. **Any future concurrency on the N+1 loop blows the burst limit
immediately**, so add 429 backoff as insurance before parallelising anything.

---

## 2. Root causes

### Bug A — `seed.py` plants a cursor that skips the backlog

[`backend/app/seed.py:213-220`](../backend/app/seed.py#L213-L220):

```python
# Cursor so the first real sync doesn't re-scan 30 days.
conn.execute("INSERT INTO sync_state (source, last_synced_at) VALUES ('granola', %s) ...",
             (_days_ago(1),))
```

[`services/granola.py:129-131`](../backend/app/services/granola.py#L129-L131) only
falls back to the 30-day lookback when `get_last_synced_at()` is `None` — and seed
guarantees it never is. So the "first real sync" was never a first sync.

Confirmed by replay: seed ran 2026-08-09 17:04 planting a cursor of 2026-08-08
17:04; the first sync ran 8 minutes later. Querying Granola with that exact cursor
returns **5 notes**. With the intended 30-day lookback: **48**. Matches the DB
exactly.

### Bug B — the cursor is a one-way ratchet off the local wall clock

[`services/granola.py:181`](../backend/app/services/granola.py#L181) does
`set_last_synced_at(ran_at)` unconditionally, where `ran_at` is **local wall-clock
at run start**, compared against Granola's **server-side `updated_at`**.

Once the cursor passes a note's `updated_at`, that note is permanently unreachable
— the cursor only moves forward. Three ways to lose data:

1. Any note behind the cursor at the time it was (wrongly) set — Bug A's 43 notes.
2. Clock skew between this machine and Granola's servers.
3. Notes updated *during* the ~20s sync run.

This is the "1 at a time, then 0" symptom: a lost note only reappears when Granola
bumps its `updated_at` (re-processing, or an edit). Note id 6 in the DB is a
July 13 meeting that surfaced on August 12 for exactly this reason.

### Bug C — updates are detected but never applied

`upsert_external_note` ([`services/notes.py`](../backend/app/services/notes.py)) is
`ON CONFLICT DO NOTHING`; it returns the existing row **untouched**. Sync then
compares stamps and sets a badge only:

```python
note, created = notes_service.upsert_external_note(payload)   # existing row, unchanged
if fetched_updated_at > stored_updated_at:
    status = SyncStatus.UPDATE_AVAILABLE      # a label, nothing more
```

Edit a note in Granola → we notice, badge it, and never refresh `title` /
`ai_summary` / `attendees`. And because the stored `source_updated_at` is never
advanced either, the comparison stays true forever: the badge is sticky and
re-fires every sync with no resolve path.

Detection was never broken. Only the write.

---

## 3. API corrections since `001_spike_findings_granola.md`

That spike is dated 2026-08-07 and is now **wrong in two places**. The README
repeats both.

### Transcripts ARE available (spike + README say "always null")

Both verified 200 on 2026-08-13:

- `GET /notes/{id}/transcript` → `{"transcript":[{"text","start_time","end_time","speaker"},...]}`
- `GET /notes/{id}?include=transcript` → transcript inline, **no extra request**

`notes.transcript` is sitting NULL for no reason. It's the intended RAG source
(PRD §4, Phase 4). Docs also note large transcripts 413 with
`TRANSCRIPT_TOO_LARGE`, in which case use the dedicated endpoint.

### `folder_membership` is richer than assumed

`GET /notes/{id}` returns `folder_membership: [leaf_folder, ...ancestors]`. Live
sample:

| Folder (leaf) | Parent |
|---|---|
| `Initech - Staff AI Engineer - Dana Whitfield` | `Jobs Not Selected` |
| `Vantage - Sr BE SWE - Alex Moreau` | `Jobs Not Selected` |
| `tbd - Sam Ortiz` | `Jobs Active` |

Leaf names follow `{company} - {title} - {POC}` — the Add-Opportunity form.
Parents (`Jobs Active`, `Applying`, `Applied`, `Jobs Not Selected`) mirror our
funnel. Not all notes have folders (2 of 6 sampled were empty) → a **hint, never
a requirement**.

**Store `folder_id`, not `folder_name`.** `fol_...` is stable; the name is a label
the user edits. Key on the id and a rename is a non-event (just refresh the cached
name). Key on the name and every rename silently orphans the association. Same
lesson as Bug B: never build identity on a mutable value.

---

## 4. Design decisions (agreed)

**Cursor:** advance to `max(updated_at)` across documents actually received, minus
a ~5 min overlap — never from the local clock. If a run returns zero documents,
leave the cursor untouched. Re-fetching is free: the upsert is idempotent and
cannot un-attach or un-dismiss anything.

**A fixed lookback and a high-water mark are the same mechanism at different
settings** — a lookback is a high-water mark with an infinite overlap. So make the
overlap the knob, and expose it:

```
[ Sync now ]  looking back [ since last sync ▾ ]
                            ├─ since last sync   (cheap, ~2s)
                            ├─ last 7 days       (~8s)
                            ├─ last 90 days      (~18s)
                            └─ everything        (no filter, ~20s)
```

This **replaces `force_full`** (a boolean secretly meaning "30 days") and retires
the README wart where `force_full` resets untriaged `new` badges.

⚠️ **30 days is not enough to recover.** It returns 48 of 57; the oldest notes were
last updated ~2026-07-20. The dial needs 90 days or "everything".

**Update semantics — column ownership:**

- **Granola owns** (refresh when `fetched_updated_at > stored_updated_at`):
  `title`, `ai_summary`, `occurred_at`, `attendees`, `transcript`,
  `source_updated_at`, folder cache
- **The human owns** (never touched): `opportunity_id`, `dismissed_at`,
  `contact_id`, `kind`

Attach/dismiss must survive re-sync exactly as they do today (there are existing
tests asserting this — keep them green).

---

## 5. Plan — 4 commits, then recovery

Order matters; see the note after the table.

| # | Commit | Migration? |
|---|---|---|
| 1 | **Cursor leak** — max-`updated_at` − overlap; drop the `seed.py` cursor; lookback dial (incl. "everything") replacing `force_full`; 429 retry/backoff | no |
| 2 | **Apply updates** — real upsert with the ownership split; `update_available` becomes a badge that resolves | no |
| 3 | **Transcripts** — `?include=transcript`, segments → `notes.transcript`; handle 413 fallback | no (`notes.transcript` exists) |
| 4 | **Folders** — `notes.external_folder_id` + `notes.external_folder_name` | **yes** (Alembic) |

Commit 1 is a correctness fix with no schema change — keep it independently
revertable/bisectable, separate from the enrichment work.

**Then: one recovery run at "everything"**, which lands all 57 notes complete.

### Why recovery is separate, and why it goes last

Fixing the cursor does **not** retroactively recover anything. The cursor sits at
`2026-08-13 17:17`; nothing that starts from it can reach backwards. Recovery is a
deliberate one-time action — which is the strongest argument for building the
lookback dial rather than leaving `force_full` hidden.

And run it *after* commit 4: the upsert refresh is gated on the stamp advancing, so
a note you never edit in Granola won't backfill transcripts/folders on its own.
Ingesting the 43 before commits 3–4 land means they arrive with `transcript = NULL`
and no folder, and nothing brings them back without an explicit backfill path.

---

## 6. Docs to correct as part of this work

- `requirements/001_spike_findings_granola.md` — transcript findings (SPIKE-1 nuance +
  the endpoints table listing `/notes/{id}/transcript` as 404) are stale.
- `README.md` — "Transcripts | always `null` via the public API" table row; the
  `force_full` bullets under Known limitations; the `update_available` limitation
  once commit 2 lands.
- `requirements/PRD.md` — §8 cursor description, if the lookback dial changes the
  contract.

Per `CLAUDE.md`: the frozen contract is mirrored by hand across
`schema.sql`/migrations ↔ `models.py` ↔ `frontend/src/lib/api.ts`. Commit 4 touches
all three.

---

## 7. Re-running the probe

Nothing here needs to be taken on faith — this reproduces the key numbers
(read-only, ~60 requests, well under the rate limit):

```python
# uv run --with python-dotenv --with httpx python probe.py   (from backend/)
import httpx, time
from dotenv import dotenv_values
K = dotenv_values(".env")["GRANOLA_API_KEY"]
c = httpx.Client(base_url="https://public-api.granola.ai/v1/",
                 headers={"Authorization": f"Bearer {K}"}, timeout=30.0)

# total notes, unfiltered
cur, total = None, 0
while True:
    p = {"page_size": 30} | ({"cursor": cur} if cur else {})
    d = c.get("notes", params=p).json()
    total += len(d["notes"]); cur = d.get("cursor")
    if not d.get("hasMore") or not cur: break
print("total notes:", total)

# how many a given lookback would return
ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 30*86400)) + ".000Z"
print("30d:", len(c.get("notes", params={"page_size": 30, "updated_after": ts}).json()["notes"]))
```

Current DB state:

```bash
docker exec job_copilot_pg psql -U dev -d job_copilot \
  -c "SELECT * FROM sync_state;" \
  -c "SELECT count(*) FROM notes WHERE source='granola';"
```

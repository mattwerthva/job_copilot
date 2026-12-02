# Opportunity merge — fold a duplicate into the keeper

*Status: M1 (merge service + endpoint) and M2 (Merge on the opportunity page) built 2026-11-12; M3 to do. Roadmap step I3e.*

A second opportunity was created for a role that was already tracked. Nothing
warned, and there is no way to combine the two: **Delete** (I3c) cascades the
duplicate's notes, emails and proposals away with it. This doc records why the
duplicate was not caught, what a merge has to move, and a guardrail at create
time.

Prior record: `016_email_calendar_plan.md` (I3c) shipped Delete as the stopgap for a
duplicate that hid a mail thread and noted "Merge is not built";
`004_phase_a_plan.md` deferred *company* merge with the trigger "note it if it
happens twice". This is the opportunity-level version, and it has now happened.

---

## 1. What happened

| | the original | the duplicate, a day later |
|---|---|---|
| created from | a recruiter email, via **Attach new** on the Mail page | a new Granola folder `Globex - Dana Whitfield`, via the Sync inbox |
| company | Globex (`company_id` resolved to the existing row) | **the same row** |
| primary POC | Dana Whitfield | **the same contact** |
| job title | `Staff AI Engineer` | `Staff SE, AI` |
| `external_folder_id` | empty | the new folder |
| attached | 33 emails, 1 status change | 2 notes, 9 pending field proposals, 2 status changes |

## 2. Why it did not match

**Job title was never a factor.** The Sync inbox matches a note to an
opportunity by **folder id only** (`notes._folder_matches_for`), and that
mapping is *learned* on the first attach (`notes._learn_folder_mapping`). The
original was born from mail, so it had no folder id, so the new folder matched
nothing and the inbox offered a prefilled "new opportunity" instead.

The prefill parsed company and POC off the folder name, and
`create_opportunity` then resolved **both to existing rows**
(`find_or_create_company`, `find_or_create_contact`, case-insensitive reuse).
So at the moment of creation the code already knew there was an open
opportunity with the same company and the same primary contact. It created the
row anyway, silently. That is the gap: not a failed match, but a found match
nobody was told about.

Not auto-attaching is still right. One company with several live roles is a
supported case (`strategy.md` §4d — status is per role), so "same company"
is evidence, not proof. Same company *and* same POC is strong evidence. The
fix is to **show it and let the human pick**.

### Knock-on: mail routing

Mail already on the original keeps routing there: its rung is `address`, and
the address index is built from the mail on that row. But the `company_name`
rung now sees two open opportunities for one name and refuses to choose
(`mail_rules` `open_ids` must be exactly one), so a *new* sender at Globex
whose address is unknown lands in triage instead of on the role. Merging
removes the ambiguity.

## 3. Merge — what has to move

Every table below references `opportunities(id) ON DELETE CASCADE`. The merge
re-points each one to the keeper **in one transaction**, then deletes the
duplicate, so the cascade finds nothing left to take.

| table | action |
|---|---|
| `notes` | re-point |
| `emails` | re-point. Rule-owned rows are re-laddered every sync anyway; `human` rows keep their decision |
| `chunks` | re-point (`opportunity_id` is denormalized for scoped retrieval) |
| `opportunity_contacts` | union: `INSERT … ON CONFLICT DO NOTHING`, then delete the duplicate's links |
| `status_changes` | re-point. The timeline shows the duplicate's history honestly; current status is a column, not derived from this |
| `field_proposals` | re-point all, **and `target_id`** where `target = 'opportunity'`: `accept` writes by `target_id`, so a proposal left aimed at the deleted row would raise `ProposalTargetMissing`. Pending ones: refresh `current_value` from the keeper (its own pending ones too, since the merge may have just filled their field). Do **not** auto-drop: two conflicting `job_title` proposals are exactly what the human should see |
| `agent_suggestions` | re-point. Open suggestions on the duplicate were about the same role. One pending row per `(opportunity_id, dedup_key)` is a unique index, so where both hold the same open suggestion the duplicate's is marked `dismissed` first and the keeper's stands |
| `briefs` | re-point. Cached artifacts; stale either way |

`tasks` hold note/email ids in their payload, not an opportunity id, so they
are unaffected.

Both rows are locked `FOR UPDATE` (in id order) before anything moves. The lock
on the duplicate also blocks a concurrent mail sync from attaching a row to it
mid-merge, which would otherwise land after the re-point and be cascaded away.
`dry_run` runs this same transaction and rolls it back, so the preview's counts
are the merge's counts.

**Scalar fields on `opportunities`: the keeper wins, empty keeper fields are
filled from the duplicate.** That is the fill-when-empty policy already used
for ingest (`strategy.md` §4c, "never silently overwrite a human edit"). Two
specifics:

- `external_folder_id` — fill when the keeper's is empty. In the case above
  this is the field that matters most: it teaches the inbox that the folder
  belongs to the keeper, so the next meeting note matches. If both are set and
  differ, keep the keeper's; the duplicate's folder will show unmatched once
  and be learned on the next attach (under-learning costs a click,
  `_learn_folder_mapping`).
- `notes` (free text) — if both are non-empty, append the duplicate's below
  the keeper's under a `Merged from #<id>` line rather than drop either.
- `primary_contact_id` — the keeper's, or the duplicate's when the keeper has none.

**Not merged:** `companies`. Both opportunities already point at one company row
here; two company rows for one employer is the separate, still-deferred company
merge.

### Surface

- `POST /api/opportunities/{keeper_id}/merge` with `{ "duplicate_id": …, "dry_run": bool }`.
  `dry_run` returns the counts without writing, for the armed preview.
  Router → `services.opportunities.merge_opportunity`; SQL stays in the
  service. Returns the keeper plus counts moved per table.
- Refuse when `keeper_id == duplicate_id`, when either is missing, or when the
  two `kind`s differ (a `reference` row is not a role).
- UI: on the opportunity page of the **keeper**, a **Merge** button with a
  text input for the other opportunity's id ("merge #___ into this one"). An
  id, not the picker: the human has already found the duplicate by the time
  they merge, and an id cannot be mis-clicked in a long list. The first click
  arms it and shows the duplicate's label and the counts that will move (a
  dry-run read of the same service), the same pattern as the armed Delete
  button; the second click merges. Merge is irreversible, which is why it is
  armed.

## 4. Guardrail — warn at create time

Wherever a new opportunity can be created — the Sync inbox prefill, **Attach
new** / **Pass** on mail, the manual New form — show the open opportunities that
share the resolved company, POC first:

> Globex already has an open role: **Staff AI Engineer** (screening), Dana
> Whitfield. **Attach to it** · Create new anyway

- Backend: a read-only lookup by company name (and optional POC name) that runs
  the same case-insensitive resolution `find_or_create_*` uses, **without
  creating**. Returned as `company_matches` on `InboxItem` next to
  `folder_matches`, and from a small endpoint for the mail and New forms.
- Warn, never block: several roles at one company is legitimate.
- Job-title similarity is deliberately **not** used. Titles vary between the
  JD, the recruiter and the meeting (the case above has three spellings), and
  company + POC already narrows to one or two rows.

## 5. Steps

| step | what | tests |
|---|---|---|
| M1 | `merge_opportunity` service + endpoint, contract mirror (`models.py` ↔ `api.ts`) | every table moves; contact union with overlap; fill-when-empty incl. `external_folder_id`; proposals' `current_value` refreshed; refusals; duplicate gone, cascade took nothing |
| M2 | **Merge** button + other-opportunity id input on the keeper's page; armed preview of what moves | dry-run returns counts and writes nothing; `npm run build` |
| M3 | `company_matches` lookup + warning on inbox, mail Attach new, New form | lookup creates nothing; POC-first ordering; closed roles excluded |

Then merge the real pair through the UI and confirm the next mail sync routes
by `company_name` again.

## 6. Out of scope

- Automatic duplicate detection over existing rows (a report of same
  company + POC pairs is a cheap follow-up if it happens again).
- Company merge (§3).
- Undo. The armed confirmation is the safety net; take a database backup before merging real rows.

## 7. Open questions

- Should the merge leave a trace on the timeline (a synthetic note "merged #N
  into #M")? Leaning no: the moved `status_changes` already show two creation
  rows, and the counts are in the response.

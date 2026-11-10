-- job_copilot schema — FROZEN CONTRACT (WP0.2). Mirrors PRD §4.
--
-- ⚠️  FROZEN AS ALEMBIC BASELINE (revision 0001). Do NOT edit table definitions
--     here anymore — this file is the snapshot the baseline migration replays for
--     a brand-new database. Every schema change from now on is a new revision
--     under `backend/alembic/versions/`. Apply/upgrade with:
--
--         cd backend && uv run alembic upgrade head
--
--     The pre-Alembic `python -m app.apply_schema` entry point has been DELETED:
--     applying this file directly builds a database missing every migration after
--     0001 and with no `alembic_version` row, which then breaks the next upgrade.
--     For a clean dev rebuild use `python -m app.seed --reset`.
--
-- Design notes:
--  * Closed sets (status, kind, meeting_type, work_mode, source) are stored as
--    plain TEXT and validated in the app layer (app/enums.py + Pydantic). No DB
--    enums — adding a status stays a one-file change (PRD §4).
--  * Every timestamp is TIMESTAMPTZ.
--  * Almost every column is nullable: "create with nothing, enrich over time"
--    (PRD §2.4). `opportunities.company` is the ONLY required business field.
--  * CREATE ... IF NOT EXISTS everywhere, so re-applying is safe and never
--    destroys data. Use --reset when you actually want a clean slate.

CREATE EXTENSION IF NOT EXISTS vector;  -- unused in MVP; the AI phase (PRD §10) needs it

-- ── shared trigger: keep updated_at honest ───────────────────────────────────
-- Services may also set updated_at explicitly; the trigger guarantees it even
-- when four different agents write four different UPDATE statements.
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;


-- ── opportunities ────────────────────────────────────────────────────────────
-- The pipeline row. `primary_contact_id` FK is added after `contacts` exists.
CREATE TABLE IF NOT EXISTS opportunities (
    id                  SERIAL PRIMARY KEY,
    company             TEXT NOT NULL,          -- the one required field; may be a
                                                -- placeholder e.g. "TBD — Jordan @ LinkedIn"
    company_url         TEXT,
    job_title           TEXT,
    jd_url              TEXT,                   -- link to the posting
    jd_text             TEXT,                   -- full JD body (future RAG source)
    jd_blurb            TEXT,                   -- short summary
    salary              TEXT,                   -- FREE TEXT, not numeric: "$180k base", "TBD"
    location            TEXT,
    work_mode           TEXT,                   -- enum WorkMode: remote|hybrid|onsite
    excitement          INTEGER,                -- 1–5
    status              TEXT NOT NULL DEFAULT 'bookmark',  -- enum Status (PRD §5)
    source              TEXT,                   -- enum OpportunitySource:
                                                -- recruiter|inbound|referral|job_board
    primary_contact_id  INTEGER,                -- FK → contacts.id, added below
    notes               TEXT,                   -- opportunity-level free text
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT opportunities_excitement_range CHECK (
        excitement IS NULL OR (excitement BETWEEN 1 AND 5)
    )
);

CREATE INDEX IF NOT EXISTS opportunities_status_idx     ON opportunities (status);
CREATE INDEX IF NOT EXISTS opportunities_updated_at_idx ON opportunities (updated_at DESC);

DROP TRIGGER IF EXISTS opportunities_set_updated_at ON opportunities;
CREATE TRIGGER opportunities_set_updated_at
    BEFORE UPDATE ON opportunities
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- ── contacts ─────────────────────────────────────────────────────────────────
-- 1 primary POC + N others per opportunity. "Primary" is recorded on the
-- opportunity (opportunities.primary_contact_id), not as a flag here.
CREATE TABLE IF NOT EXISTS contacts (
    id              SERIAL PRIMARY KEY,
    opportunity_id  INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    title           TEXT,   -- free text: recruiter / hiring_manager / engineer / ...
    email           TEXT,
    phone           TEXT,
    company         TEXT,   -- recruiting firm may differ from the hiring company
    notes           TEXT
);

CREATE INDEX IF NOT EXISTS contacts_opportunity_id_idx ON contacts (opportunity_id);

-- Deferred FK: opportunities.primary_contact_id → contacts.id.
-- ON DELETE SET NULL so deleting a contact just clears the pointer.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'opportunities_primary_contact_fk'
    ) THEN
        ALTER TABLE opportunities
            ADD CONSTRAINT opportunities_primary_contact_fk
            FOREIGN KEY (primary_contact_id) REFERENCES contacts(id) ON DELETE SET NULL;
    END IF;
END $$;


-- ── notes (notes AND meetings — single-table inheritance) ─────────────────────
-- "A meeting is a note with extra data" (PRD §2.5). kind='note' → the
-- meeting-only columns are NULL. This table is the future embedding/RAG source.
CREATE TABLE IF NOT EXISTS notes (
    id                  SERIAL PRIMARY KEY,
    -- NULLABLE on purpose: NULL = unassigned ingest-inbox item awaiting attach.
    opportunity_id      INTEGER REFERENCES opportunities(id) ON DELETE CASCADE,
    kind                TEXT NOT NULL DEFAULT 'note',   -- enum Kind: note|meeting
    contact_id          INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    title               TEXT,
    body                TEXT,       -- typed note content / summary body
    ai_summary          TEXT,       -- Granola's AI summary now; our LLM later
    occurred_at         TIMESTAMPTZ,-- meeting time, or the note's date

    -- meeting-only (NULL when kind='note') ---------------------------------
    meeting_type        TEXT,       -- enum MeetingType: in_person|zoom|teams|phone|other
    attendees           JSONB,      -- [{"name": ..., "email": ...}] off the invite
    transcript          TEXT,

    -- provenance -----------------------------------------------------------
    source              TEXT NOT NULL DEFAULT 'manual',  -- enum Source: manual|granola|email|llm
    external_id         TEXT,       -- e.g. Granola document id (dedup key)
    source_updated_at   TIMESTAMPTZ,-- powers new / update_available / up_to_date

    -- ADDITION beyond PRD §4, required by `POST /api/notes/{id}/dismiss` (PRD §6):
    -- non-NULL = Matt ignored this ingest item; it stops appearing in the inbox.
    dismissed_at        TIMESTAMPTZ,

    -- ADDITION beyond the original PRD §4/WP0.2 freeze, authorized correction
    -- for WP1.4 (requirements/spike_findings_granola.md): persisted badge for
    -- the ingest inbox (enum SyncStatus: new|update_available|up_to_date).
    -- Written by `services.granola.sync()` after each item's categorization;
    -- read straight off the row by `services.notes.list_inbox` (no query
    -- change needed there — it already does `SELECT *`). Defaults to
    -- 'up_to_date' so manually-created / never-synced rows still satisfy
    -- `InboxItem.sync_status`'s NOT NULL enum field.
    sync_status          TEXT DEFAULT 'up_to_date',

    -- NOTE: revision 0003 adds external_folder_id / external_folder_name /
    -- web_url here. They are NOT in this file because it is frozen as the 0001
    -- baseline — see the banner at the top. A fresh database gets them by
    -- running the migrations, never by applying this file.

    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Dedup key for every ingest path. Partial unique index so manual rows (which
-- have no external_id) are unconstrained. This is what makes re-sync idempotent.
CREATE UNIQUE INDEX IF NOT EXISTS notes_source_external_id_key
    ON notes (source, external_id) WHERE external_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS notes_opportunity_id_idx ON notes (opportunity_id);
-- The Granola sync inbox: opportunity_id IS NULL AND source='granola'.
CREATE INDEX IF NOT EXISTS notes_inbox_idx ON notes (source) WHERE opportunity_id IS NULL;

DROP TRIGGER IF EXISTS notes_set_updated_at ON notes;
CREATE TRIGGER notes_set_updated_at
    BEFORE UPDATE ON notes
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- ── emails (manual for MVP) ──────────────────────────────────────────────────
-- Separate table from notes because real email integration (PRD §10, Phase 3)
-- has a genuinely different shape. Same provenance + timeline pattern.
CREATE TABLE IF NOT EXISTS emails (
    id              SERIAL PRIMARY KEY,
    opportunity_id  INTEGER REFERENCES opportunities(id) ON DELETE CASCADE,
    contact_id      INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    from_addr       TEXT,
    subject         TEXT,
    body            TEXT,
    notes           TEXT,           -- Matt's annotation ABOUT the email
    occurred_at     TIMESTAMPTZ,    -- email date
    source          TEXT NOT NULL DEFAULT 'manual',  -- enum Source: manual|gmail
    external_id     TEXT,           -- future message-id dedup
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS emails_source_external_id_key
    ON emails (source, external_id) WHERE external_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS emails_opportunity_id_idx ON emails (opportunity_id);


-- ── status_changes (auto-logged history) ─────────────────────────────────────
-- Thin append-only audit written by the opportunity service on every status
-- transition. Feeds the activity timeline. Never updated, never deleted.
CREATE TABLE IF NOT EXISTS status_changes (
    id              SERIAL PRIMARY KEY,
    opportunity_id  INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    from_status     TEXT,                   -- NULL on first set (row creation)
    to_status       TEXT NOT NULL,
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS status_changes_opportunity_id_idx
    ON status_changes (opportunity_id, changed_at DESC);


-- ── sync_state (ingest cursors) ──────────────────────────────────────────────
-- ADDITION beyond PRD §4, required by PRD §8 ("store last_synced_at"). One row
-- per ingest source, keyed by the Source enum value (currently just 'granola').
CREATE TABLE IF NOT EXISTS sync_state (
    source          TEXT PRIMARY KEY,       -- enum Source, e.g. 'granola'
    last_synced_at  TIMESTAMPTZ,            -- cursor: fetch items updated since this
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

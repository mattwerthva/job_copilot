"""Application settings, loaded from environment / backend/.env (pydantic-settings).

Every secret lives here and nowhere else. `GRANOLA_API_KEY` is optional on
purpose: the whole app must boot and run without it (PRD §8 — live Granola calls
gate on the key being present; everything else is fixture-driven).
"""

from datetime import UTC, datetime
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "job-copilot"
    environment: str = "development"

    # Frontend dev server runs on 5175 (chosen to coexist with the sibling POCs).
    cors_origins: str = "http://localhost:5175,http://127.0.0.1:5175"

    # --- Database (this project's own Postgres on host port 5435) ---
    database_url: str = "postgresql://dev:devpass@localhost:5435/job_copilot"
    # Backups shell out to pg_dump INSIDE this container (docker-compose.yml
    # pins the name). The host's pg_dump is whatever Homebrew installed — on
    # this machine v13 against a v17 server, which pg_dump refuses outright.
    # Using the container's binary means the version always matches the server
    # by construction, with no version detection to get wrong.
    postgres_container: str = "job_copilot_pg"

    # --- Granola (read-only public API) ---
    granola_api_key: str = ""
    granola_base_url: str = "https://public-api.granola.ai/v1"
    # How many days back the first sync (no cursor yet) reaches.
    granola_initial_lookback_days: int = 30
    # Safety margin subtracted when the cursor is derived from the newest
    # `updated_at` we actually received: covers notes edited *during* a run and
    # any clock skew between us and Granola. Re-fetching is free (the upsert is
    # idempotent); missing a note is not.
    granola_cursor_overlap_minutes: int = 5

    # --- Google (read-only Gmail + Calendar; 016_email_calendar_plan.md I1) ---
    # Both paths are relative to backend/, like `.env`, and both sit in the
    # gitignored `.google/`. The client file comes from the Cloud console; the
    # token is written by `make google-auth`. A setting rather than a constant
    # so a shared client file is a config change (plan D1, sharing).
    google_client_secret_path: str = ".google/client_secret.json"
    google_token_path: str = ".google/token.json"
    # ── Gmail sync (ingest I3, worker task kinds) ───────────────────────────
    # A sync is owed this long after the last one STARTED. Each one re-lists
    # the whole window (cheap: ids only) and reads headers only for new ids.
    gmail_sync_interval_seconds: int = 900
    # The first sync reads every header in the window: ~700 at I2's count, a
    # few minutes with Gmail's per-minute quota backoff. MUST EXCEED IT.
    gmail_sync_lease_seconds: int = 1800
    gmail_body_lease_seconds: int = 120
    gmail_body_concurrency: int = 2

    # --- Anthropic (extraction; Phase B) ---
    # Optional on purpose, same as the Granola key: the app boots and every
    # non-extraction path works without it. Tests never supply one — extraction
    # is exercised against stored response fixtures, never the network.
    anthropic_api_key: str = ""
    # The model id lives in settings, not as a literal in the service, so a
    # cost/quality re-measurement is a config change rather than a code change.
    anthropic_model: str = "claude-opus-5"
    # Effort is a setting for the SAME reason the model id is:
    # `006_phase_b_model_cost.md` §6 settles model choice by running the same notes
    # through several models and grouping accept rate by model, and §7 wants
    # low-vs-medium swept the same way. Both are then a config change.
    #
    # Set EXPLICITLY rather than left to the default, because on claude-opus-5
    # omitting `thinking` runs adaptive thinking at `high` — thinking bills as
    # output, so the default is an unbounded output bill, not a free one. That
    # changed from Opus 4.8, where omitting it meant off.
    #
    # EMPTY STRING OMITS THE PARAMETER. Needed for a real case, not tidiness:
    # `output_config.effort` is rejected outright by claude-haiku-4-5, which is
    # one of the models §6 tells you to benchmark. Without this the Haiku arm
    # of that comparison 400s and the reason is not obvious from the error.
    extraction_effort: str = "medium"
    # Bumped whenever the extraction PROMPT changes. Stamped on every proposal
    # and on `notes.extraction_version`, so "what still needs re-processing?"
    # is a query rather than a guess — and a bad batch is one DELETE. The gate
    # cannot see our own pipeline changing, so we version the pipeline.
    #
    # 1 -> 2 (Phase E, Commit 0a): the source text gained `body` as a labelled
    # section, and the prompt gained `jd_url` / `jd_text`. EVERY note becomes
    # outstanding, not only the never-extracted ones — the already-extracted
    # notes were read without their typed text, which is the defect.
    extraction_prompt_version: int = 2
    # Effort for the STREAMED calls (brief, chat). A setting for the same reason
    # `extraction_effort` is one: re-measuring cost against quality is then a
    # config change rather than a code change.
    #
    # Deliberately NOT `thinking={"type": "disabled"}` to make briefs cheaper.
    # On claude-opus-5 disabled thinking is capped at `high` effort anyway, and
    # below that it has two documented failure modes — tool calls emitted as
    # plain text, and `<thinking>` tags leaking into the visible answer, which
    # on a STREAM the user watches happen. Lower effort is the same saving
    # without either.
    brief_effort: str = "medium"
    #: Bumped when the brief/chat PROMPT changes, so a stored chat message
    #: records which prompt produced it — same reason as
    #: `extraction_prompt_version`.
    #: 2 — corpus chat gained the pipeline ledger and `· opp N` note headers
    #: (`requirements/011_pipeline_ledger.md`).
    brief_prompt_version: int = 2

    # --- agent runs (Phase E, Commit 1) ---
    # Effort for each turn of the tool loop. "medium" to match the brief, as the
    # cheaper starting point; whether a multi-step run repays `high` is a
    # measurement for `agent_runs`, not a guess made here.
    agent_effort: str = "medium"
    # The hard cap on model calls per run. The last one is made with tools off,
    # so it answers; the run still ends as `cap_hit`, never as `completed`.
    # 8 → 10 (Commit 2): run 3 needed 7 rounds of reading and filing plus an
    # error retry, and the forced answer now takes a call of its own.
    agent_max_iterations: int = 10

    # --- the pipeline sweep (026 S5; decisions 1 and 6) ---
    # A role in `interviewing`/`screening` is a candidate after this many days
    # waiting: on the employer's reply when the ball is theirs, on anything
    # from them when it is ours. Starting values, to tune against accept rate.
    sweep_active_days: int = 7
    # An `applied` role is a candidate this long after the later of its last
    # inbound contact and the day it moved into `applied`.
    sweep_applied_days: int = 21
    # At most this many opportunities per run. Measured: run 10 reviewed 7
    # `interviewing` roles in 6 of 10 calls. The rest wait for the next run;
    # what a run examined is not re-read until something new happens or
    # `sweep_active_days` pass (`services/sweep.py`).
    sweep_max_opportunities: int = 8
    # Lease: run 9 took 108s and run 10 81s; a run is at most the cap's 10
    # calls. Doubled per attempt like every lease.
    sweep_lease_seconds: int = 900
    # SPEND CEILING, in runs per day (~$0.30–0.45 each, measured runs 9–10).
    # A cron line runs it once; this bounds a button pressed repeatedly.
    sweep_daily_limit: int = 3

    # --- Voyage (embeddings; Phase C Commit 5) ---
    # Anthropic does not serve an embeddings API, so this is the one second
    # vendor in the app. Optional like every other key: the whole app boots and
    # every non-retrieval path works without it.
    voyage_api_key: str = ""
    # The model id is a setting, but its DIMENSION is not — that is frozen in
    # migration 0009's `vector(N)`. Changing this model is a migration plus a
    # full re-embed, and `services/embeddings.py` asserts the width rather than
    # letting a mismatch surface as a Postgres error three steps later.
    voyage_model: str = "voyage-3"
    #: Bumped when the CHUNKING or the model changes, so "what still needs
    #: re-embedding?" is a query. Same mechanism as extraction_prompt_version.
    #:
    #: 1 -> 2 on 2026-09-14: neither the chunker nor the model moved, but a
    #: `sync(force_refresh=True, lookback=EVERYTHING)` re-ingested every note to
    #: backfill `body`, and a force-refresh is INVISIBLE to every other
    #: staleness signal — it rewrites our columns while Granola's `updated_at`
    #: stays put, so `source_updated_at > embedded_at` cannot fire either (see
    #: `services.chunks.needing_embedding`). The version is the correct lever
    #: precisely because the change was ours. It re-embeds the whole corpus,
    #: which is also what the Phase D baseline needs.
    embedding_version: int = 2
    # Voyage's FREE TIER is 3 requests/minute and 10K tokens/minute until a
    # payment method is on file — and the 200M free tokens for the voyage-3
    # series apply either way, so a card lifts throughput without changing the
    # bill. These two defaults are set to clear the free tier; set the interval
    # to 0 once the account has standard limits, or a backfill crawls for no
    # reason.
    #
    # Learned by measurement on 2026-09-03: the first backfill attempt died
    # after 2 of 100 notes because 64-chunk batches were ~30K tokens, three
    # times the per-minute allowance in a single request.
    voyage_max_tokens_per_request: int = 8_000
    voyage_min_request_interval: float = 21.0

    # ── the worker (Phase E, Commit 0c — 013_processing_pipeline.md §7) ─────────
    # How long an idle worker sleeps between looking for work. Under a backlog
    # it never sleeps: a free slot is filled as soon as it frees.
    worker_poll_seconds: float = 5.0
    # LEASES — a claimed task becomes claimable again this long after its
    # claim, doubling per attempt (which is also the retry backoff). MUST
    # EXCEED THE SLOWEST RUN, or a live task is re-claimed and runs twice.
    # Embedding is paced at ~21s a request on Voyage's free tier and a long
    # transcript is several requests; extraction is one synchronous call.
    embed_lease_seconds: int = 900
    extract_lease_seconds: int = 600
    task_max_attempts: int = 3
    # Extraction calls in flight at once. Embedding has no setting: it is 1
    # while `embeddings._pace` holds the free tier's 3 RPM — see the handler.
    extract_concurrency: int = 4
    # SPEND CEILING: extract_note tasks per day (done today + in flight). At
    # ~$0.02 a note this is ~$2/day. Over it, tasks stay pending until tomorrow
    # — a cap is not an error. Day boundary is the database's.
    extract_daily_limit: int = 100
    # Extraction is owed only for text that changed AFTER this. It is what keeps
    # the ~120 notes deliberately left unextracted in Phase E 0b out of the
    # queue; the prompt version deliberately plays no part (re-extracting after
    # a prompt change stays a manual `make extract`). Chosen so the worker's
    # first pass found nothing owed against the dev database on 2026-10-07.
    extraction_cutover: datetime = datetime(2026, 10, 7, tzinfo=UTC)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def anthropic_configured(self) -> bool:
        """True when a console key is present, so live extraction is allowed."""
        return self.anthropic_api_key.startswith("sk-ant-")

    @property
    def granola_configured(self) -> bool:
        """True when a workspace key is present, so live Granola calls are allowed."""
        return self.granola_api_key.startswith("grn_")


@lru_cache
def get_settings() -> Settings:
    return Settings()

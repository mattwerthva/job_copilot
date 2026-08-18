"""Application settings, loaded from environment / backend/.env (pydantic-settings).

Every secret lives here and nowhere else. `GRANOLA_API_KEY` is optional on
purpose: the whole app must boot and run without it (PRD §8 — live Granola calls
gate on the key being present; everything else is fixture-driven).
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "job-copilot2"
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

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def granola_configured(self) -> bool:
        """True when a workspace key is present, so live Granola calls are allowed."""
        return self.granola_api_key.startswith("grn_")


@lru_cache
def get_settings() -> Settings:
    return Settings()

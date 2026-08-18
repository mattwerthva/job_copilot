"""One rule about which databases may be destroyed, and one way to back up.

**The rule: a database is DISPOSABLE if and only if its name ends in `_test`.**
Everything else — `job_copilot` included — holds real data and is protected.

That single predicate drives three separate guards (the test suite, the seeder,
the migration runner), so there is exactly one thing to reason about and one
thing to change. Naming is the whole mechanism: no flags, no `--force`, no
environment sniffing, no "am I in production?" heuristic that is wrong the one
time it matters.

Why naming rather than a config switch: a switch can be forgotten, and the
failure is silent and total. A name travels with the connection string, appears
in every log line and error message, and is the same value the human typed.
`job_copilot` can never be seeded or rebuilt by this code, and no amount of
misconfiguration changes that.

⚠️ **`_dev` is deliberately NOT disposable.** It was in this list briefly and
removed, because the word is a trap in this project: `job_copilot` is described
as "the dev database" throughout the docs, its credentials are `dev`/`devpass`,
and it holds the only copy of months of real job-search data. Anyone creating
`job_copilot_dev` would most likely be making a *copy of real data*, not a
scratch database. One suffix is more bulletproof than two.
"""

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

#: The only suffix that marks a database as safe to destroy and repopulate.
DISPOSABLE_SUFFIXES = ("_test",)

#: Backups land here — gitignored, alongside the repo so they're easy to find.
BACKUP_DIR = Path(__file__).resolve().parents[2] / "backups"


def database_name(database_url: str) -> str:
    """The bare database name from a connection URL."""
    return urlparse(database_url).path.lstrip("/")


def is_disposable(database_url: str) -> bool:
    """True when this database may be dropped, seeded, or rebuilt at will."""
    return database_name(database_url).endswith(DISPOSABLE_SUFFIXES)


def require_disposable(database_url: str, action: str) -> None:
    """Raise unless the target database is disposable.

    A `raise`, never an `assert` — `python -O` strips asserts, and a safety
    interlock that can be compiled away is not one.
    """
    name = database_name(database_url)
    if not is_disposable(database_url):
        raise RuntimeError(
            f"refusing to {action}: database {name!r} holds real data.\n"
            f"Only databases whose name ends in "
            f"{' or '.join(DISPOSABLE_SUFFIXES)} may be seeded or rebuilt.\n"
            f"If you want a scratch database, create one named '{name}_test' "
            f"and point DATABASE_URL at it."
        )


def dump(database_url: str, label: str = "manual") -> Path:
    """`pg_dump` the database to `backups/`, returning the file written.

    Runs pg_dump **inside the Postgres container**, not on the host. pg_dump
    refuses to run against a server with a newer major version, and the host
    binary is whatever the developer's package manager installed — on this
    machine, v13 against a v17 server, which fails outright. The container's
    binary matches its own server by construction, so there is no version
    detection to get wrong and no second code path to test.

    Plain SQL (not custom format) so a restore is `psql < file` with no extra
    tooling, and so the file stays greppable when you are trying to work out
    what you lost.

    Raises if the dump fails for any reason. A backup step that silently does
    nothing is worse than no backup at all, because you will trust it.
    """
    from app.config import get_settings

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    name = database_name(database_url)
    target = BACKUP_DIR / f"{name}_{stamp}_{label}.sql"
    user = urlparse(database_url).username or "postgres"

    try:
        with target.open("w") as handle:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    get_settings().postgres_container,
                    "pg_dump",
                    "--no-owner",
                    "--clean",
                    "--if-exists",
                    "-U",
                    user,
                    "-d",
                    name,
                ],
                stdout=handle,
                check=True,
            )
    except Exception:
        target.unlink(missing_ok=True)  # never leave a truncated dump behind
        raise

    if target.stat().st_size == 0:
        target.unlink()
        raise RuntimeError(f"pg_dump produced an empty file for {name!r}")
    return target

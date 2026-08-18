from logging.config import fileConfig

from alembic.script import ScriptDirectory
from sqlalchemy import engine_from_config, pool

from alembic import context
from app import dbsafety
from app.config import get_settings

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Single source of truth for the connection string: our own app settings
# (backend/.env), NOT the placeholder in alembic.ini. This makes `alembic` on
# the CLI, the app, and the test suite all point at the same database.
#
# The app uses psycopg 3, but SQLAlchemy (Alembic's engine layer) defaults a
# plain `postgresql://` URL to the psycopg2 driver, which we don't install. Force
# the psycopg3 dialect so Alembic reuses the driver we already depend on.
_db_url = get_settings().database_url
if _db_url.startswith("postgresql://"):
    _db_url = _db_url.replace("postgresql://", "postgresql+psycopg://", 1)
config.set_main_option("sqlalchemy.url", _db_url)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# No SQLAlchemy ORM in this project (raw psycopg by design) — so there is no
# metadata to diff and `--autogenerate` is unavailable. Migrations are written
# by hand with `op.execute("<raw SQL>")`. This is the deliberate tradeoff of
# using Alembic purely as a migration runner.
target_metadata = None

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    # Runs BEFORE the migration connection is opened, deliberately — see the
    # transaction note in _backup_before_changing_real_data.
    _backup_before_changing_real_data()

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


def _stored_revision() -> str | None:
    """Read `alembic_version` on its own short-lived connection.

    Plain SQL rather than `MigrationContext.configure(connection)`. Using that
    against the migration's own connection leaves an uncommitted transaction
    open, and alembic's DDL then rolls back at close while STILL printing
    "Running upgrade 0003 -> 0004" — a migration that reports success and
    changes nothing. Found the hard way on 0004.
    """
    from app.db import query_one

    try:
        row = query_one("SELECT version_num FROM alembic_version")
    except Exception:
        return None  # table absent — database has never been migrated
    return row["version_num"] if row else None


def _backup_before_changing_real_data() -> None:
    """`pg_dump` a non-disposable database before any migration touches it.

    This lives in `env.py` because EVERY path that runs a migration goes through
    it — the `alembic` CLI, `app.db_migrate`, the seeder, the test suite. A
    wrapper script would only protect people who remember to use the wrapper,
    which is nobody at 11pm.

    Two conditions, both structural rather than judgement calls:

    * disposable databases (`*_test`) are skipped — the suite rebuilds its
      schema on every run and dumping that would be pure noise.
    * nothing is dumped unless the schema is actually about to change, so
      read-only commands and no-op upgrades cost nothing.

    A failure here is deliberately fatal: if the backup cannot be written, the
    migration does not run. A backup step that silently skips is worse than
    none, because you will trust it.
    """
    database_url = get_settings().database_url
    if dbsafety.is_disposable(database_url):
        return

    head = ScriptDirectory.from_config(config).get_current_head()
    current = _stored_revision()
    if current == head:
        return  # nothing pending — no schema change, no backup needed

    path = dbsafety.dump(database_url, label=f"premigration_{current or 'base'}")
    print(f"  backup written before migrating: {path}")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

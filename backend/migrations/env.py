from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
from app.core.database import Base, assert_firewatch_database

# Importing app.models registers every model's Table on Base.metadata so
# Alembic autogeneration can see the full schema. The import is required
# for its side effect even though no names from it are used directly.
import app.models  # noqa: F401

# This is the Alembic Config object, which provides access to the values
# within backend/alembic.ini.
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Every model's table lives on this single metadata object -- see
# app/core/database.py.
target_metadata = Base.metadata

# The database URL always comes from the application's own Settings, never
# hardcoded here and never read from alembic.ini's (intentionally blank)
# sqlalchemy.url. assert_firewatch_database() is called before the URL is
# ever handed to Alembic/SQLAlchemy, so a misconfigured DATABASE_NAME or
# DATABASE_URL is rejected before any connection is attempted -- the same
# safety check app/core/database.py's get_engine() enforces for the app
# itself. The URL string is never printed or logged.
_settings = get_settings()
assert_firewatch_database(_settings)
config.set_main_option("sqlalchemy.url", _settings.DATABASE_URL)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL and not an Engine, though
    an Engine is acceptable here as well. By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the script
    output.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine and associate a
    connection with the context.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

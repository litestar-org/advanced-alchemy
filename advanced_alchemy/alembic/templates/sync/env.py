"""Synchronous Alembic migration environment template.

When ``alembic-postgresql-enum`` is installed and the target dialect is
PostgreSQL, importing it registers autogenerate comparators for PostgreSQL
``ENUM`` types.
"""

import contextlib
import importlib
from typing import TYPE_CHECKING, cast

from alembic.autogenerate import rewriter
from sqlalchemy import engine_from_config, pool

from advanced_alchemy.base import metadata_registry
from alembic import context

if TYPE_CHECKING:
    from typing import Optional

    from sqlalchemy.engine import Connection, Engine

    from advanced_alchemy.alembic.commands import AlembicCommandConfig

__all__ = ("do_run_migrations", "run_migrations_offline", "run_migrations_online")


config: "AlembicCommandConfig" = context.config  # type: ignore
writer = rewriter.Rewriter()

if config.db_url.startswith("postgresql"):
    with contextlib.suppress(ModuleNotFoundError):
        importlib.import_module("alembic_postgresql_enum")


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    context.configure(
        url=config.db_url,
        target_metadata=metadata_registry.get(config.bind_key),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=config.compare_type,
        version_table=config.version_table_name,
        version_table_schema=config.version_table_schema,
        version_table_pk=config.version_table_pk,
        user_module_prefix=config.user_module_prefix,
        render_as_batch=config.render_as_batch,
        process_revision_directives=writer,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: "Connection") -> None:
    """Run migrations."""
    context.configure(
        connection=connection,
        target_metadata=metadata_registry.get(config.bind_key),
        compare_type=config.compare_type,
        version_table=config.version_table_name,
        version_table_schema=config.version_table_schema,
        version_table_pk=config.version_table_pk,
        user_module_prefix=config.user_module_prefix,
        render_as_batch=config.render_as_batch,
        process_revision_directives=writer,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    Reuses a shared connection from ``config.attributes["connection"]`` or a
    caller-supplied ``config.engine`` without disposing it. When neither is
    provided, creates a local ``NullPool`` engine from configuration and
    disposes it in a ``finally`` block.

    Raises:
        RuntimeError: If the engine cannot be created from the config.
    """
    existing_connection = cast("Optional[Connection]", config.attributes.get("connection"))
    if existing_connection is not None:
        do_run_migrations(connection=existing_connection)
        return

    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = config.db_url
    provided_engine = cast("Optional[Engine]", config.engine)
    should_dispose = provided_engine is None
    connectable = provided_engine or engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    if connectable is None:  # pyright: ignore[reportUnnecessaryComparison]
        msg = "Could not get engine from config.  Please ensure your `alembic.ini` according to the official Alembic documentation."
        raise RuntimeError(
            msg,
        )

    try:
        with connectable.connect() as connection:
            do_run_migrations(connection=connection)
    finally:
        if should_dispose:
            connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

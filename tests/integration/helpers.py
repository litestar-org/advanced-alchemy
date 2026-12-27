"""Shared integration test helpers for session isolation, table cleanup, and engine matrices."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import TYPE_CHECKING, Union

import pytest
from pytest_databases.helpers import get_xdist_worker_id
from sqlalchemy import Engine, MetaData, delete, func, select, text, true
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from advanced_alchemy.exceptions import RepositoryError

if TYPE_CHECKING:
    from _pytest.mark.structures import ParameterSet

logger = logging.getLogger(__name__)

_NON_SAVEPOINT_DIALECT_PREFIXES: tuple[str, ...] = ("sqlite", "duckdb", "spanner", "cockroachdb")

SYNC_ENGINE_PARAMS: tuple[ParameterSet, ...] = (
    pytest.param(
        "sqlite_engine",
        marks=[pytest.mark.sqlite, pytest.mark.integration, pytest.mark.xdist_group("sqlite")],
    ),
    pytest.param(
        "duckdb_engine",
        marks=[pytest.mark.duckdb, pytest.mark.integration, pytest.mark.xdist_group("duckdb")],
    ),
    pytest.param(
        "oracle18c_engine",
        marks=[pytest.mark.oracledb_sync, pytest.mark.integration, pytest.mark.xdist_group("oracle18")],
    ),
    pytest.param(
        "oracle26ai_engine",
        marks=[pytest.mark.oracledb_sync, pytest.mark.integration, pytest.mark.xdist_group("oracle26")],
    ),
    pytest.param(
        "psycopg_engine",
        marks=[pytest.mark.psycopg_sync, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
    ),
    pytest.param(
        "cockroachdb_engine",
        marks=[pytest.mark.cockroachdb_sync, pytest.mark.integration, pytest.mark.xdist_group("cockroachdb")],
    ),
    pytest.param(
        "mssql_engine",
        marks=[pytest.mark.mssql_sync, pytest.mark.integration, pytest.mark.xdist_group("mssql")],
    ),
    pytest.param(
        "spanner_engine",
        marks=[pytest.mark.spanner, pytest.mark.integration, pytest.mark.xdist_group("spanner")],
    ),
    pytest.param(
        "mock_sync_engine",
        marks=[pytest.mark.mock_sync, pytest.mark.integration, pytest.mark.xdist_group("mock")],
    ),
)

ASYNC_ENGINE_PARAMS: tuple[ParameterSet, ...] = (
    pytest.param(
        "aiosqlite_engine",
        marks=[pytest.mark.aiosqlite, pytest.mark.integration, pytest.mark.xdist_group("sqlite")],
    ),
    pytest.param(
        "asyncmy_engine",
        marks=[pytest.mark.asyncmy, pytest.mark.integration, pytest.mark.xdist_group("mysql")],
    ),
    pytest.param(
        "asyncpg_engine",
        marks=[pytest.mark.asyncpg, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
    ),
    pytest.param(
        "psycopg_async_engine",
        marks=[pytest.mark.psycopg_async, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
    ),
    pytest.param(
        "cockroachdb_async_engine",
        marks=[pytest.mark.cockroachdb_async, pytest.mark.integration, pytest.mark.xdist_group("cockroachdb")],
    ),
    pytest.param(
        "mssql_async_engine",
        marks=[pytest.mark.mssql_async, pytest.mark.integration, pytest.mark.xdist_group("mssql")],
    ),
    pytest.param(
        "oracle18c_async_engine",
        marks=[pytest.mark.oracledb_async, pytest.mark.integration, pytest.mark.xdist_group("oracle18")],
    ),
    pytest.param(
        "oracle26ai_async_engine",
        marks=[pytest.mark.oracledb_async, pytest.mark.integration, pytest.mark.xdist_group("oracle26")],
    ),
    pytest.param(
        "mock_async_engine",
        marks=[pytest.mark.mock_async, pytest.mark.integration, pytest.mark.xdist_group("mock")],
    ),
)

__all__ = (
    "ASYNC_ENGINE_PARAMS",
    "SYNC_ENGINE_PARAMS",
    "CleanupError",
    "async_clean_tables",
    "clean_tables",
    "get_worker_id",
    "isolated_async_session",
    "isolated_sync_session",
    "supports_savepoints",
)


class CleanupError(RepositoryError):
    """Error raised when table cleanup verification detects leftover rows."""


def get_worker_id(request: pytest.FixtureRequest | None = None) -> str:
    """Return the active pytest-xdist worker ID, or ``'master'`` outside xdist."""
    _ = request
    return get_xdist_worker_id() or "master"


def supports_savepoints(engine: Union[Engine, AsyncEngine]) -> bool:
    """Return whether ``engine`` supports nested savepoint isolation reliably."""
    dialect_name = engine.dialect.name.lower()
    return not dialect_name.startswith(_NON_SAVEPOINT_DIALECT_PREFIXES)


@contextmanager
def isolated_sync_session(engine: Engine) -> Generator[Session, None, None]:
    """Yield a sync SQLAlchemy session wrapped in a rolled-back transaction and optional savepoint."""
    connection = engine.connect()
    transaction = connection.begin()
    savepoint = None
    session_instance: Session | None = None
    try:
        session_instance = Session(bind=connection, expire_on_commit=False)
        if supports_savepoints(engine):
            savepoint = connection.begin_nested()
        yield session_instance
    finally:
        if session_instance is not None:
            with suppress(Exception):
                session_instance.rollback()
            with suppress(Exception):
                session_instance.close()
        if savepoint is not None and savepoint.is_active:
            with suppress(Exception):
                savepoint.rollback()
        if transaction.is_active:
            with suppress(Exception):
                transaction.rollback()
        with suppress(Exception):
            connection.close()


@asynccontextmanager
async def isolated_async_session(async_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Yield an async SQLAlchemy session wrapped in a rolled-back transaction and optional savepoint."""
    connection = await async_engine.connect()
    transaction = await connection.begin()
    savepoint = None
    session_instance: AsyncSession | None = None
    try:
        session_factory = async_sessionmaker(bind=connection, expire_on_commit=False)
        session_instance = session_factory()
        if supports_savepoints(async_engine):
            savepoint = await connection.begin_nested()
        yield session_instance
    finally:
        if session_instance is not None:
            with suppress(Exception):
                await session_instance.rollback()
            with suppress(Exception):
                await session_instance.close()
        if savepoint is not None and savepoint.is_active:
            with suppress(Exception):
                await savepoint.rollback()
        if transaction.is_active:
            with suppress(Exception):
                await transaction.rollback()
        with suppress(Exception):
            await connection.close()


def clean_tables(engine: Engine, metadata: MetaData, *, verify: bool = False) -> None:
    """Delete all rows from tables registered on ``metadata`` in reverse dependency order."""
    tables = list(reversed(metadata.sorted_tables))
    if not tables:
        return
    dialect_name = engine.dialect.name.lower()
    is_spanner = dialect_name.startswith("spanner")
    is_mysql = dialect_name.startswith("mysql")

    with engine.begin() as conn:
        if is_mysql:
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        try:
            for table in tables:
                stmt = delete(table).where(true()) if is_spanner else delete(table)
                conn.execute(stmt)
        finally:
            if is_mysql:
                conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

        if verify:
            for table in tables:
                count = conn.execute(select(func.count()).select_from(table)).scalar()
                if count and count > 0:
                    msg = f"table {table.name} still contains {count} rows after cleanup"
                    raise CleanupError(msg)


async def async_clean_tables(engine: AsyncEngine, metadata: MetaData, *, verify: bool = False) -> None:
    """Delete all rows asynchronously from tables registered on ``metadata`` in reverse dependency order."""
    tables = list(reversed(metadata.sorted_tables))
    if not tables:
        return
    dialect_name = engine.dialect.name.lower()
    is_spanner = dialect_name.startswith("spanner")
    is_mysql = dialect_name.startswith("mysql")

    async with engine.begin() as conn:
        if is_mysql:
            await conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        try:
            for table in tables:
                stmt = delete(table).where(true()) if is_spanner else delete(table)
                await conn.execute(stmt)
        finally:
            if is_mysql:
                await conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

        if verify:
            for table in tables:
                count = (await conn.execute(select(func.count()).select_from(table))).scalar()
                if count and count > 0:
                    msg = f"table {table.name} still contains {count} rows after cleanup"
                    raise CleanupError(msg)

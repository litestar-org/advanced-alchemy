"""Pytest configuration and shared database fixtures for integration tests."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Generator
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import NonCallableMagicMock, create_autospec

import pytest
import pytest_asyncio
from pytest import FixtureRequest
from pytest_databases import PostgresServiceProtocol, register_plugins
from pytest_databases.docker.cockroachdb import CockroachDBService
from pytest_databases.docker.mssql import MSSQLService
from pytest_databases.docker.mysql import MySQLService
from pytest_databases.docker.oracle import OracleService
from pytest_databases.docker.spanner import SpannerService
from pytest_databases.embedded.duckdb import DuckDBService
from pytest_databases.embedded.sqlite import SqliteService, provide_sqlite_service
from sqlalchemy import Dialect, Engine, NullPool, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import Session

from tests.integration import helpers as test_helpers
from tests.integration.helpers import (
    ASYNC_ENGINE_PARAMS,
    SYNC_ENGINE_PARAMS,
    get_worker_id,
    isolated_async_session,
    isolated_sync_session,
)
from tests.integration.repository_fixtures import *  # noqa: F403

if TYPE_CHECKING:
    from pytest import MonkeyPatch

_PGCRYPTO_INIT_SQL = (
    "DO $$ BEGIN "
    "IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pgcrypto') "
    "THEN CREATE EXTENSION IF NOT EXISTS pgcrypto; "
    "END IF; "
    "END $$;"
)

_ORACLE_CONNECT_ARGS: dict[str, Any] = {
    "retry_count": 5,
    "retry_delay": 1,
}

_DATABASE_PLUGINS: tuple[str, ...] = (
    "pytest_databases.docker",
    "pytest_databases.docker.rustfs",
    "pytest_databases.docker.mysql",
    "pytest_databases.docker.oracle",
    "pytest_databases.docker.postgres",
    "pytest_databases.docker.spanner",
    "pytest_databases.docker.cockroachdb",
    "pytest_databases.docker.mssql",
    "pytest_databases.embedded.duckdb",
    "pytest_databases.embedded.postgres",
    "pytest_databases.embedded.sqlite",
)


@pytest.fixture(scope="session", autouse=True)
def configure_safe_logging(request: pytest.FixtureRequest) -> None:
    """Configure safe stream logging handlers to avoid closed-stream errors under xdist."""

    class SafeStreamHandler(logging.StreamHandler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                super().emit(record)
            except (ValueError, OSError):
                pass

    problematic_loggers = (
        "sqlalchemy.engine.Engine",
        "sqlalchemy.engine",
        "sqlalchemy.pool",
        "tests.integration.helpers",
        "xdist.remote",
        "xdist",
    )

    for logger_name in problematic_loggers:
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.addHandler(SafeStreamHandler())
        logger.setLevel(logging.WARNING)
        logger.propagate = False

    def cleanup() -> None:
        for logger_name in problematic_loggers:
            logger = logging.getLogger(logger_name)
            for handler in logger.handlers:
                try:
                    handler.flush()
                    handler.close()
                except Exception:
                    pass

    request.addfinalizer(cleanup)


@pytest.fixture(autouse=True)
def _patch_bases(monkeypatch: MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """Replace shared declarative bases per test to keep metadata isolated."""
    from sqlalchemy.orm import DeclarativeBase

    from advanced_alchemy import base, mixins

    class NewUUIDBase(mixins.UUIDPrimaryKey, base.CommonTableAttributes, DeclarativeBase): ...

    class NewUUIDAuditBase(
        mixins.UUIDPrimaryKey,
        base.CommonTableAttributes,
        mixins.AuditColumns,
        DeclarativeBase,
    ): ...

    class NewUUIDv6Base(mixins.UUIDv6PrimaryKey, base.CommonTableAttributes, DeclarativeBase): ...

    class NewUUIDv6AuditBase(
        mixins.UUIDv6PrimaryKey,
        base.CommonTableAttributes,
        mixins.AuditColumns,
        DeclarativeBase,
    ): ...

    class NewUUIDv7Base(mixins.UUIDv7PrimaryKey, base.CommonTableAttributes, DeclarativeBase): ...

    class NewUUIDv7AuditBase(
        mixins.UUIDv7PrimaryKey,
        base.CommonTableAttributes,
        mixins.AuditColumns,
        DeclarativeBase,
    ): ...

    class NewNanoIDBase(mixins.NanoIDPrimaryKey, base.CommonTableAttributes, DeclarativeBase): ...

    class NewNanoIDAuditBase(
        mixins.NanoIDPrimaryKey,
        base.CommonTableAttributes,
        mixins.AuditColumns,
        DeclarativeBase,
    ): ...

    class NewBigIntBase(mixins.BigIntPrimaryKey, base.CommonTableAttributes, DeclarativeBase): ...

    class NewBigIntAuditBase(
        mixins.BigIntPrimaryKey,
        base.CommonTableAttributes,
        mixins.AuditColumns,
        DeclarativeBase,
    ): ...

    class NewIdentityBase(mixins.IdentityPrimaryKey, base.CommonTableAttributes, DeclarativeBase): ...

    class NewIdentityAuditBase(
        mixins.IdentityPrimaryKey,
        base.CommonTableAttributes,
        mixins.AuditColumns,
        DeclarativeBase,
    ): ...

    monkeypatch.setattr(base, "UUIDBase", NewUUIDBase)
    monkeypatch.setattr(base, "UUIDAuditBase", NewUUIDAuditBase)
    monkeypatch.setattr(base, "UUIDv6Base", NewUUIDv6Base)
    monkeypatch.setattr(base, "UUIDv6AuditBase", NewUUIDv6AuditBase)
    monkeypatch.setattr(base, "UUIDv7Base", NewUUIDv7Base)
    monkeypatch.setattr(base, "UUIDv7AuditBase", NewUUIDv7AuditBase)
    monkeypatch.setattr(base, "NanoIDBase", NewNanoIDBase)
    monkeypatch.setattr(base, "NanoIDAuditBase", NewNanoIDAuditBase)
    monkeypatch.setattr(base, "BigIntBase", NewBigIntBase)
    monkeypatch.setattr(base, "BigIntAuditBase", NewBigIntAuditBase)
    monkeypatch.setattr(base, "IdentityBase", NewIdentityBase)
    monkeypatch.setattr(base, "IdentityAuditBase", NewIdentityAuditBase)


def pytest_configure(config: pytest.Config) -> None:
    """Register database fixture plugins for integration tests."""
    register_plugins(config, *_DATABASE_PLUGINS, ignore_missing=True)


@pytest.fixture(scope="session")
def postgres_gucs() -> dict[str, str]:
    """Disable durability settings on ephemeral PostgreSQL test containers."""
    return {"fsync": "off", "synchronous_commit": "off", "full_page_writes": "off"}


@pytest.fixture(scope="session")
def mysql_command() -> list[str]:
    """Disable redo-log and binlog fsyncs on ephemeral MySQL test containers."""
    return ["--innodb-flush-log-at-trx-commit=0", "--sync-binlog=0"]


@pytest.fixture(scope="session")
def cockroachdb_command() -> str:
    """Run the single-node CockroachDB test cluster on an in-memory store."""
    return "start-single-node --insecure --store=type=mem,size=2GiB"


@pytest.fixture(scope="session")
def postgres_init_sql() -> str:
    """Install pgcrypto once per Docker PostgreSQL database when available."""
    return _PGCRYPTO_INIT_SQL


@pytest.fixture(scope="session")
def embedded_postgres_init_sql() -> str:
    """Install pgcrypto once per embedded PostgreSQL database when available."""
    return _PGCRYPTO_INIT_SQL


@pytest.fixture(scope="session")
def cockroachdb_psycopg_url(cockroachdb_service: CockroachDBService) -> str:
    """Return a session-scoped connection URL for CockroachDB using psycopg."""
    return cockroachdb_service.url("cockroachdb+psycopg")


@pytest.fixture(scope="session")
def cockroachdb_asyncpg_url(cockroachdb_service: CockroachDBService) -> str:
    """Return a session-scoped connection URL for CockroachDB using asyncpg."""
    return cockroachdb_service.url("cockroachdb+asyncpg", include_driver_opts=False)


@pytest.fixture(scope="session")
def mssql_pyodbc_url(mssql_service: MSSQLService) -> str:
    """Return a connection URL for SQL Server using pyodbc."""
    return mssql_service.url("mssql+pyodbc")


@pytest.fixture(scope="session")
def mssql_aioodbc_url(mssql_service: MSSQLService) -> str:
    """Return a connection URL for SQL Server using aioodbc with MARS enabled."""
    return mssql_service.url("mssql+aioodbc", query={"MARS_Connection": "yes"})


@pytest.fixture(scope="session")
def mysql_asyncmy_url(mysql_service: MySQLService) -> str:
    """Return a connection URL for MySQL using asyncmy."""
    return mysql_service.url("mysql+asyncmy")


@pytest.fixture(scope="session")
def oracle18c_url(oracle_18c_service: OracleService) -> str:
    """Return a connection URL for Oracle 18c using oracledb."""
    return oracle_18c_service.url("oracle+oracledb")


@pytest.fixture(scope="session")
def oracle26ai_url(oracle_26ai_service: OracleService) -> str:
    """Return a connection URL for Oracle 26ai using oracledb."""
    return oracle_26ai_service.url("oracle+oracledb")


@pytest.fixture(scope="session")
def postgres_asyncpg_url(postgres_any_service: PostgresServiceProtocol) -> str:
    """Return a connection URL for the active PostgreSQL backend using asyncpg."""
    return postgres_any_service.url("postgresql+asyncpg")


@pytest.fixture(scope="session")
def postgres_psycopg_url(postgres_any_service: PostgresServiceProtocol) -> str:
    """Return a connection URL for the active PostgreSQL backend using psycopg."""
    return postgres_any_service.url("postgresql+psycopg")


@pytest.fixture(scope="session")
def spanner_url(spanner_service: SpannerService) -> str:
    """Return a SQLAlchemy connection URL for the Cloud Spanner emulator."""
    return spanner_service.url()


@pytest.fixture(scope="session")
def spanner_client(
    spanner_service: SpannerService,
    monkeypatch_session: MonkeyPatch,
) -> Generator[Any, None, None]:
    """Provide a session-scoped Google Cloud Spanner client connected to the emulator."""
    from google.api_core.client_options import ClientOptions
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import spanner as spanner_module

    monkeypatch_session.setenv("SPANNER_EMULATOR_HOST", spanner_service.endpoint)
    monkeypatch_session.setenv("GOOGLE_CLOUD_PROJECT", spanner_service.project)

    client_cls: Any = spanner_module.Client
    credentials_cls: Any = AnonymousCredentials
    client_options_cls: Any = ClientOptions

    client: Any = client_cls(
        project=spanner_service.project,
        credentials=credentials_cls(),
        client_options=client_options_cls(api_endpoint=spanner_service.endpoint),
    )
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(scope="session")
def duckdb_engine(duckdb_service: DuckDBService) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine backed by embedded DuckDB."""
    engine = create_engine(f"duckdb:///{duckdb_service.dsn}", poolclass=NullPool)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def oracle18c_engine(oracle18c_url: str) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine for Oracle 18c."""
    engine = create_engine(oracle18c_url, poolclass=NullPool, connect_args=_ORACLE_CONNECT_ARGS)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def oracle26ai_engine(oracle26ai_url: str) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine for Oracle 26ai."""
    engine = create_engine(oracle26ai_url, poolclass=NullPool, connect_args=_ORACLE_CONNECT_ARGS)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def psycopg_engine(postgres_psycopg_url: str) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine for PostgreSQL using psycopg."""
    engine = create_engine(postgres_psycopg_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def mssql_engine(mssql_pyodbc_url: str) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine for SQL Server using pyodbc."""
    engine = create_engine(mssql_pyodbc_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def sqlite_engine(sqlite_service: SqliteService) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine backed by embedded SQLite."""
    engine = create_engine(
        f"sqlite:///{sqlite_service.dsn}",
        poolclass=NullPool,
        connect_args={
            "timeout": 30,
            "check_same_thread": False,
        },
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def spanner_engine(spanner_url: str, spanner_client: Any) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine for Cloud Spanner."""
    engine = create_engine(spanner_url, poolclass=NullPool, connect_args={"client": spanner_client})
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def cockroachdb_engine(cockroachdb_psycopg_url: str) -> Generator[Engine, None, None]:
    """Provide a session-scoped SQLAlchemy Engine for CockroachDB using psycopg."""
    engine = create_engine(cockroachdb_psycopg_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def mock_sync_engine() -> Generator[NonCallableMagicMock, None, None]:
    """Return a mocked sync Engine instance."""
    mock = cast(NonCallableMagicMock, create_autospec(Engine, instance=True))
    mock.dialect = create_autospec(Dialect, instance=True)
    mock.dialect.name = "mock"
    mock.dialect.server_version_info = None
    yield mock


@pytest.fixture(scope="session", name="engine", params=SYNC_ENGINE_PARAMS)
def engine(request: FixtureRequest) -> Engine:
    """Parametrized fixture providing sync SQLAlchemy engines."""
    return cast(Engine, request.getfixturevalue(request.param))


@pytest.fixture()
def session(engine: Engine, request: FixtureRequest) -> Generator[Session, None, None]:
    """Provide a per-test sync SQLAlchemy session with transaction isolation."""
    if "mock_sync_engine" in request.fixturenames or getattr(engine.dialect, "name", "") == "mock":
        session_mock = create_autospec(Session, instance=True)
        session_mock.bind = engine
        yield session_mock
        return
    with isolated_sync_session(engine) as session_instance:
        yield session_instance


@pytest.fixture(autouse=True)
def _auto_clean_sync_db(request: FixtureRequest) -> Generator[None, None, None]:
    """Clean movie and relationship filter tables after sync engine tests."""
    if "engine" not in request.fixturenames or any(
        fixture in request.fixturenames
        for fixture in ("test_session_sync", "uuid_test_session_sync", "bigint_test_session_sync")
    ):
        yield
        return

    if not any(name in request.fixturenames for name in ("movie_model_sync", "relationship_models_sync")):
        yield
        return

    active_engine = request.getfixturevalue("engine")
    yield

    if getattr(active_engine.dialect, "name", "") == "mock":
        return

    try:
        movie_metadata = getattr(request.node, "_movie_model_metadata", None)
        if movie_metadata is not None:
            test_helpers.clean_tables(active_engine, movie_metadata)
    except Exception as e:
        logging.getLogger(__name__).warning("Sync cleanup failed: %s", e)


@pytest_asyncio.fixture(autouse=True, loop_scope="function")
async def _auto_clean_async_db(request: FixtureRequest) -> AsyncGenerator[None, None]:
    """Clean movie and relationship filter tables after async engine tests."""
    if "async_engine" not in request.fixturenames or any(
        fixture in request.fixturenames
        for fixture in ("test_session_async", "uuid_test_session_async", "bigint_test_session_async")
    ):
        yield
        return

    if not any(name in request.fixturenames for name in ("movie_model_async", "relationship_models_async")):
        yield
        return

    active_engine = request.getfixturevalue("async_engine")
    yield

    if getattr(active_engine.dialect, "name", "") == "mock":
        return

    try:
        movie_metadata = getattr(request.node, "_movie_model_metadata", None)
        if movie_metadata is not None:
            await test_helpers.async_clean_tables(active_engine, movie_metadata)
    except Exception as e:
        logging.getLogger(__name__).warning("Async cleanup failed: %s", e)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def aiosqlite_engine(
    tmp_path_factory: pytest.TempPathFactory,
    request: pytest.FixtureRequest,
) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLite engine using a file separate from ``sqlite_engine``."""
    worker_id = get_worker_id(request)
    with provide_sqlite_service(tmp_path_factory.getbasetemp(), name=f"pytest_databases_async_{worker_id}") as service:
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{service.dsn}",
            poolclass=NullPool,
            connect_args={
                "timeout": 30,
                "check_same_thread": False,
            },
        )
        try:
            yield engine
        finally:
            await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def asyncmy_engine(mysql_asyncmy_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for MySQL using asyncmy."""
    engine = create_async_engine(mysql_asyncmy_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def asyncpg_engine(postgres_asyncpg_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for PostgreSQL using asyncpg."""
    engine = create_async_engine(postgres_asyncpg_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def psycopg_async_engine(postgres_psycopg_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for PostgreSQL using psycopg."""
    engine = create_async_engine(postgres_psycopg_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def cockroachdb_async_engine(cockroachdb_asyncpg_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for CockroachDB using asyncpg."""
    engine = create_async_engine(cockroachdb_asyncpg_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def mssql_async_engine(mssql_aioodbc_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for SQL Server using aioodbc."""
    engine = create_async_engine(mssql_aioodbc_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def oracle18c_async_engine(oracle18c_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for Oracle 18c."""
    engine = create_async_engine(oracle18c_url, poolclass=NullPool, connect_args=_ORACLE_CONNECT_ARGS)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def oracle26ai_async_engine(oracle26ai_url: str) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a session-scoped async SQLAlchemy Engine for Oracle 26ai."""
    engine = create_async_engine(oracle26ai_url, poolclass=NullPool, connect_args=_ORACLE_CONNECT_ARGS)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def mock_async_engine() -> AsyncGenerator[NonCallableMagicMock, None]:
    """Return a mocked AsyncEngine instance."""
    mock = cast(NonCallableMagicMock, create_autospec(AsyncEngine, instance=True))
    mock.dialect = create_autospec(Dialect, instance=True)
    mock.dialect.name = "mock"
    mock.dialect.server_version_info = None
    yield mock


@pytest.fixture(scope="session", name="async_engine", params=ASYNC_ENGINE_PARAMS)
def async_engine(request: FixtureRequest) -> AsyncEngine:
    """Parametrized fixture providing async SQLAlchemy engines."""
    return cast(AsyncEngine, request.getfixturevalue(request.param))


@pytest_asyncio.fixture(loop_scope="function")
async def async_session(
    async_engine: AsyncEngine,
    request: FixtureRequest,
) -> AsyncGenerator[AsyncSession, None]:
    """Provide a per-test async SQLAlchemy session with transaction isolation."""
    if "mock_async_engine" in request.fixturenames or getattr(async_engine.dialect, "name", "") == "mock":
        session_mock = create_autospec(AsyncSession, instance=True)
        session_mock.bind = async_engine
        yield session_mock
        return
    with_ctx = isolated_async_session(async_engine)
    async with with_ctx as session_instance:
        yield session_instance

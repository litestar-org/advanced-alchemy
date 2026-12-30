from __future__ import annotations

import asyncio
import inspect as py_inspect
import sqlite3
from collections.abc import Generator
from io import StringIO
from operator import itemgetter
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock
from uuid import UUID

import pytest
import sqlalchemy
import sqlalchemy.ext.asyncio
from _pytest.monkeypatch import MonkeyPatch
from alembic.util.exc import CommandError
from anyio import Path as AsyncPath
from pytest import CaptureFixture, FixtureRequest
from pytest_lazy_fixtures import lf
from sqlalchemy import Connection, Engine, ForeignKey, NullPool, String, event, inspect, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.pool import AsyncAdaptedQueuePool, StaticPool

from advanced_alchemy import base, mixins
from advanced_alchemy.alembic import commands
from advanced_alchemy.alembic.utils import drop_all, dump_tables
from advanced_alchemy.config.asyncio import AlembicAsyncConfig
from advanced_alchemy.config.sync import AlembicSyncConfig
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.extensions.litestar import EngineConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from advanced_alchemy.utils.fixtures import open_fixture_sync
from advanced_alchemy.utils.sync_tools import async_
from tests.helpers import maybe_async
from tests.integration.helpers import ASYNC_ENGINE_PARAMS, SYNC_ENGINE_PARAMS
from tests.integration.repository_fixtures import SchemaManager

pytestmark = [
    pytest.mark.integration,
]


@pytest.fixture(
    params=[param for param in SYNC_ENGINE_PARAMS if param.values[0] != "mock_sync_engine"],
)
def sync_sqlalchemy_config(request: FixtureRequest) -> Generator[SQLAlchemySyncConfig, None, None]:
    engine = cast(Engine, request.getfixturevalue(request.param))
    orm_registry = base.create_registry()
    yield SQLAlchemySyncConfig(
        engine_instance=engine,
        session_maker=sessionmaker(bind=engine, expire_on_commit=False),
        metadata=orm_registry.metadata,
    )


@pytest.fixture(
    params=[param for param in ASYNC_ENGINE_PARAMS if param.values[0] != "mock_async_engine"],
)
def async_sqlalchemy_config(
    request: FixtureRequest,
) -> Generator[SQLAlchemyAsyncConfig, None, None]:
    async_engine = cast(AsyncEngine, request.getfixturevalue(request.param))
    orm_registry = base.create_registry()
    yield SQLAlchemyAsyncConfig(
        engine_instance=async_engine,
        session_maker=async_sessionmaker(bind=async_engine, expire_on_commit=False),
        metadata=orm_registry.metadata,
    )


@pytest.fixture(
    params=[lf("sync_sqlalchemy_config"), lf("async_sqlalchemy_config")],
    ids=["sync", "async"],
)
def any_config(request: FixtureRequest) -> Generator[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig, None, None]:
    """Return a config for the current test."""
    if isinstance(request.param, SQLAlchemyAsyncConfig):
        request.getfixturevalue("async_sqlalchemy_config")
    else:
        request.getfixturevalue("sync_sqlalchemy_config")
    if request.param.metadata is not None:
        base.metadata_registry.set(request.param.bind_key, request.param.metadata)
    yield request.param  # type: ignore[no-any-return]


@pytest.fixture()
def alembic_commands(
    any_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig,
) -> Generator[commands.AlembicCommands, None, None]:
    if any_config.metadata is not None:
        base.metadata_registry.set(any_config.bind_key, any_config.metadata)
    yield commands.AlembicCommands(
        sqlalchemy_config=any_config,
    )


@pytest.fixture()
def tmp_project_dir(monkeypatch: MonkeyPatch, tmp_path: Path) -> Generator[Path, None, None]:
    path = tmp_path / "project_dir"
    path.mkdir(exist_ok=True)
    monkeypatch.chdir(path)
    yield path


@pytest.mark.unit
def test_alembic_command_config_propagates_alembic_options() -> None:
    sqlalchemy_config = SQLAlchemySyncConfig(
        connection_string="sqlite://",
        bind_key="analytics",
        alembic_config=AlembicSyncConfig(
            version_table_name="custom_alembic_versions",
            version_table_schema="custom_schema",
            render_as_batch=False,
            compare_type=True,
            user_module_prefix="sqlalchemy.",
        ),
    )

    command_config = commands.AlembicCommands(sqlalchemy_config).config

    assert command_config.bind_key == "analytics"
    assert command_config.version_table_name == "custom_alembic_versions"
    assert command_config.version_table_schema == "custom_schema"
    assert command_config.render_as_batch is False
    assert command_config.compare_type is True
    assert command_config.user_module_prefix == "sqlalchemy."


@pytest.mark.sqlite
@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("offline", [False, True], ids=["online", "offline"])
@pytest.mark.parametrize("schema", [None, "custom_schema"], ids=["default_schema", "custom_schema"])
def test_alembic_version_table_schema(
    tmp_project_dir: Path, async_mode: bool, offline: bool, schema: str | None
) -> None:
    database = tmp_project_dir / "main.db"
    schema_database = tmp_project_dir / "custom.db"
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if async_mode:
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{database}",
            alembic_config=AlembicAsyncConfig(version_table_schema=schema),
        )
    else:
        sqlalchemy_config = SQLAlchemySyncConfig(
            connection_string=f"sqlite:///{database}",
            alembic_config=AlembicSyncConfig(version_table_schema=schema),
        )
    engine = sqlalchemy_config.get_engine()
    if schema is not None:
        sync_engine = engine.sync_engine if isinstance(engine, AsyncEngine) else engine

        @event.listens_for(sync_engine, "connect")
        def attach_schema(dbapi_connection: Any, connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("ATTACH DATABASE ? AS custom_schema", (str(schema_database),))
            cursor.close()

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        migration_commands.revision(message="version table schema", rev_id="schema_test")
        output = StringIO()
        migration_commands.config.output_buffer = output
        migration_commands.upgrade(sql=offline)

        if offline:
            table = "custom_schema.alembic_versions" if schema else "alembic_versions"
            assert f"CREATE TABLE {table}" in output.getvalue()
            assert f"INSERT INTO {table}" in output.getvalue()
        else:
            with sqlite3.connect(schema_database if schema else database) as connection:
                assert connection.execute("SELECT version_num FROM alembic_versions").fetchall() == [("schema_test",)]
            if schema is not None:
                with sqlite3.connect(database) as connection:
                    assert (
                        connection.execute("SELECT name FROM sqlite_master WHERE name = 'alembic_versions'").fetchall()
                        == []
                    )
    finally:
        if isinstance(engine, AsyncEngine):
            asyncio.run(engine.dispose())
        else:
            engine.dispose()


def _add_create_table_to_revision(rev_path: Path, table_name: str) -> None:
    rev_source = rev_path.read_text(encoding="utf-8")
    rev_path.write_text(
        rev_source.replace(
            'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
            (
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                f'    op.create_table("{table_name}", sa.Column("id", sa.Integer(), primary_key=True))'
            ),
        ),
        encoding="utf-8",
    )


@pytest.mark.sqlite
@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize(
    "poolclass",
    [None, StaticPool],
    ids=["default_pool", "static_pool"],
)
def test_alembic_sync_preserves_in_memory_database(tmp_project_dir: Path, poolclass: Any) -> None:
    """Sync online migrations must not dispose a caller-owned in-memory engine."""
    engine_config = EngineConfig(poolclass=poolclass) if poolclass is not None else EngineConfig()
    sqlalchemy_config = SQLAlchemySyncConfig(
        connection_string="sqlite:///:memory:",
        engine_config=engine_config,
    )
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="create sync memory table", rev_id="mem_sync_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), "sync_memory_items")

        migration_commands.upgrade(revision="head")

        assert engine.pool is pool_before
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
            assert {"sync_memory_items", "alembic_versions"} <= tables
            versions = list(connection.execute(text("SELECT version_num FROM alembic_versions")).scalars().all())
            assert versions == ["mem_sync_001"]
    finally:
        engine.dispose()


@pytest.mark.sqlite
@pytest.mark.xdist_group("sqlite")
def test_alembic_sync_preserves_caller_pooled_connections(tmp_project_dir: Path) -> None:
    """Sync online migrations must not dispose or tear down a caller-owned QueuePool."""
    database = tmp_project_dir / "pooled_sync.db"
    sqlalchemy_config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{database}")
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.pool

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        closed_connections = 0

        @event.listens_for(engine, "close")
        def _count_close(_dbapi_connection: Any, _connection_record: Any) -> None:
            nonlocal closed_connections
            closed_connections += 1

        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        migration_commands.revision(message="pooled sync test", rev_id="pool_sync_001")
        migration_commands.upgrade(revision="head")

        assert engine.pool is pool_before
        assert closed_connections == 0
        with engine.connect() as connection:
            versions = list(connection.execute(text("SELECT version_num FROM alembic_versions")).scalars().all())
            assert versions == ["pool_sync_001"]
    finally:
        engine.dispose()


@pytest.mark.aiosqlite
@pytest.mark.xdist_group("sqlite")
def test_alembic_async_preserves_in_memory_database(tmp_project_dir: Path) -> None:
    """Async online migrations must not dispose a caller-owned in-memory StaticPool engine."""
    sqlalchemy_config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.sync_engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="create async memory table", rev_id="mem_async_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), "async_memory_items")

        migration_commands.upgrade(revision="head")

        assert engine.sync_engine.pool is pool_before

        async def _verify() -> tuple[set[str], list[str]]:
            async with engine.connect() as connection:
                tables = set(await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
                result = await connection.execute(text("SELECT version_num FROM alembic_versions"))
                return tables, list(result.scalars().all())

        tables, versions = asyncio.run(_verify())
        assert {"async_memory_items", "alembic_versions"} <= tables
        assert versions == ["mem_async_001"]
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.aiosqlite
@pytest.mark.xdist_group("sqlite")
def test_alembic_async_pooled_engine_detaches_without_disposing_or_cross_loop_leak(tmp_project_dir: Path) -> None:
    """Async pooled engines must stay usable across subsequent event loops without disposing the caller's pool."""
    database = tmp_project_dir / "pooled_async.db"
    sqlalchemy_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{database}",
        engine_config=EngineConfig(
            poolclass=AsyncAdaptedQueuePool,
            pool_size=1,
            max_overflow=0,
        ),
    )
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.sync_engine.pool
    connection_loops: dict[int, asyncio.AbstractEventLoop] = {}

    @event.listens_for(engine.sync_engine, "connect")
    def _record_connect_loop(dbapi_connection: Any, _connection_record: Any) -> None:
        connection_loops[id(dbapi_connection)] = asyncio.get_running_loop()

    @event.listens_for(engine.sync_engine, "checkout")
    def _assert_same_loop(dbapi_connection: Any, _connection_record: Any, _connection_proxy: Any) -> None:
        created_loop = connection_loops.get(id(dbapi_connection))
        current_loop = asyncio.get_running_loop()
        if created_loop is not None and created_loop is not current_loop:
            msg = f"Pooled connection bound to loop {id(created_loop)} reused on loop {id(current_loop)}"
            raise RuntimeError(msg)

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")

        rev1 = migration_commands.revision(message="first table", rev_id="pool_async_001")
        assert rev1 is not None
        assert not isinstance(rev1, list)
        _add_create_table_to_revision(Path(rev1.path), "async_pool_first")
        migration_commands.upgrade(revision="head")

        rev2 = migration_commands.revision(message="second table", rev_id="pool_async_002")
        assert rev2 is not None
        assert not isinstance(rev2, list)
        _add_create_table_to_revision(Path(rev2.path), "async_pool_second")
        migration_commands.upgrade(revision="head")

        assert engine.sync_engine.pool is pool_before

        async def _verify() -> tuple[set[str], list[str]]:
            async with engine.connect() as connection:
                tables = set(await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
                result = await connection.execute(text("SELECT version_num FROM alembic_versions"))
                return tables, list(result.scalars().all())

        tables, versions = asyncio.run(_verify())
        assert {"async_pool_first", "async_pool_second", "alembic_versions"} <= tables
        assert versions == ["pool_async_002"]
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.parametrize(
    "driver",
    [
        pytest.param(
            "asyncpg",
            marks=[pytest.mark.asyncpg, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
        pytest.param(
            "psycopg_async",
            marks=[pytest.mark.psycopg_async, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
    ],
)
def test_alembic_postgres_async_pooled_engine_survives_across_event_loops(
    request: FixtureRequest,
    tmp_project_dir: Path,
    driver: str,
) -> None:
    """Real async PostgreSQL pooled engines must remain reusable across event loops without pool disposal."""
    url = cast(
        str,
        request.getfixturevalue("postgres_asyncpg_url" if driver == "asyncpg" else "postgres_psycopg_url"),
    )
    sqlalchemy_config = SQLAlchemyAsyncConfig(
        connection_string=url,
        engine_config=EngineConfig(pool_size=1, max_overflow=0),
    )
    engine = sqlalchemy_config.get_engine()
    version_table = sqlalchemy_config.alembic_config.version_table_name
    table_names = ("pg_pool_preserve_first", "pg_pool_preserve_second")

    async def _reset_db() -> None:
        async with engine.begin() as connection:
            for tbl in table_names:
                await connection.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
            await connection.execute(text(f"DROP TABLE IF EXISTS {version_table}"))
        await engine.dispose()

    asyncio.run(_reset_db())
    pool_before = engine.sync_engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")

        rev1 = migration_commands.revision(message="first pg table", rev_id="pg_pool_001")
        assert rev1 is not None
        assert not isinstance(rev1, list)
        _add_create_table_to_revision(Path(rev1.path), table_names[0])
        migration_commands.upgrade(revision="head")

        rev2 = migration_commands.revision(message="failing pg migration", rev_id="pg_pool_002")
        assert rev2 is not None
        assert not isinstance(rev2, list)
        rev2_path = Path(rev2.path)
        rev2_original = rev2_path.read_text(encoding="utf-8")
        rev2_path.write_text(
            rev2_original.replace(
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                (
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                    '    raise RuntimeError("simulated pg migration failure")'
                ),
            ),
            encoding="utf-8",
        )
        with pytest.raises(RuntimeError, match="simulated pg migration failure"):
            migration_commands.upgrade(revision="head")

        rev2_path.write_text(rev2_original, encoding="utf-8")
        _add_create_table_to_revision(rev2_path, table_names[1])
        migration_commands.upgrade(revision="head")

        assert engine.sync_engine.pool is pool_before

        async def _verify() -> tuple[set[str], list[str]]:
            async with engine.connect() as connection:
                tables = set(await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
                result = await connection.execute(text(f"SELECT version_num FROM {version_table}"))
                versions = list(result.scalars().all())
            await engine.dispose()
            return tables, versions

        tables, versions = asyncio.run(_verify())
        assert set(table_names) <= tables
        assert versions == ["pg_pool_002"]
    finally:
        asyncio.run(_reset_db())


@pytest.mark.sqlite
@pytest.mark.xdist_group("sqlite")
def test_alembic_sync_uses_shared_connection_attribute(tmp_project_dir: Path) -> None:
    """Sync template should support sharing an active connection via ``config.attributes['connection']``."""
    sqlalchemy_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="shared sync connection", rev_id="shared_sync_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), "shared_sync_items")

        with engine.connect() as connection:
            migration_commands.config.attributes["connection"] = connection
            migration_commands.upgrade(revision="head")

        assert engine.pool is pool_before
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
            assert {"shared_sync_items", "alembic_versions"} <= tables
            versions = list(connection.execute(text("SELECT version_num FROM alembic_versions")).scalars().all())
            assert versions == ["shared_sync_001"]
    finally:
        engine.dispose()


@pytest.mark.aiosqlite
@pytest.mark.xdist_group("sqlite")
async def test_alembic_async_uses_shared_connection_attribute_in_running_loop(tmp_project_dir: Path) -> None:
    """Async template should run inside an active event loop when ``config.attributes['connection']`` is supplied."""
    sqlalchemy_config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.sync_engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="shared async connection", rev_id="shared_async_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), "shared_async_items")

        def _run_upgrade(sync_connection: Connection) -> None:
            migration_commands.config.attributes["connection"] = sync_connection
            migration_commands.upgrade(revision="head")

        async with engine.connect() as connection:
            await connection.run_sync(_run_upgrade)

        assert engine.sync_engine.pool is pool_before
        async with engine.connect() as connection:
            tables = set(await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
            result = await connection.execute(text("SELECT version_num FROM alembic_versions"))
            assert {"shared_async_items", "alembic_versions"} <= tables
            assert list(result.scalars().all()) == ["shared_async_001"]
    finally:
        await engine.dispose()


@pytest.mark.sqlite
@pytest.mark.xdist_group("sqlite")
def test_alembic_use_connection_sync_managed_and_shared(tmp_project_dir: Path) -> None:
    """Sync ``use_connection()`` should run migrations, preserve the engine, and clean up attributes."""
    sqlalchemy_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="use connection sync", rev_id="use_sync_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), "use_sync_items")

        with migration_commands.use_connection() as cmds:
            assert cmds is migration_commands
            assert isinstance(cmds.config.attributes["connection"], Connection)
            cmds.current()
            cmds.upgrade(revision="head")

        assert "connection" not in migration_commands.config.attributes
        assert engine.pool is pool_before

        with engine.connect() as connection:
            with migration_commands.use_connection(connection) as cmds:
                assert cmds.config.attributes["connection"] is connection
                cmds.current()
            assert not connection.closed
            assert "connection" not in migration_commands.config.attributes
            tables = set(inspect(connection).get_table_names())
            versions = list(connection.execute(text("SELECT version_num FROM alembic_versions")).scalars().all())
            assert {"use_sync_items", "alembic_versions"} <= tables
            assert versions == ["use_sync_001"]
    finally:
        engine.dispose()


@pytest.mark.aiosqlite
@pytest.mark.xdist_group("sqlite")
async def test_alembic_use_connection_async_in_running_loop(tmp_project_dir: Path) -> None:
    """Async ``use_connection()`` should run commands inside an active event loop without manual ``run_sync``."""
    sqlalchemy_config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.sync_engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        output = StringIO()
        migration_commands.config.output_buffer = output

        async with migration_commands.use_connection() as cmds:
            assert isinstance(cmds, commands.AsyncAlembicCommands)
            assert cmds.config is migration_commands.config
            assert cmds.sqlalchemy_config is sqlalchemy_config
            assert cmds.config.attributes["connection"] is cmds.connection.sync_connection
            await cmds.list_templates()
            await cmds.init(directory="migrations")
            script = await cmds.revision(message="use connection async", rev_id="use_async_001")
            assert script is not None
            assert not isinstance(script, list)
            rev_file = AsyncPath(script.path)
            rev_source = await rev_file.read_text(encoding="utf-8")
            await rev_file.write_text(
                rev_source.replace(
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                    (
                        'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                        '    op.create_table("use_async_items", sa.Column("id", sa.Integer(), primary_key=True))'
                    ),
                ).replace(
                    'def schema_downgrades() -> None:\n    """schema downgrade migrations go here."""\n    pass',
                    (
                        'def schema_downgrades() -> None:\n    """schema downgrade migrations go here."""\n'
                        '    op.drop_table("use_async_items")'
                    ),
                ),
                encoding="utf-8",
            )
            await cmds.upgrade(revision="head")
            await cmds.current(check_heads=False)
            await cmds.history(indicate_current=True)
            await cmds.heads()
            await cmds.branches()
            await cmds.ensure_version()
            await cmds.show("head")
            await cmds.downgrade(revision="base")
            await cmds.upgrade(revision="head")

        assert "connection" not in migration_commands.config.attributes
        assert engine.sync_engine.pool is pool_before

        with pytest.raises(ImproperConfigurationError, match="after exiting"):
            await cmds.current()

        async with engine.connect() as connection:
            async with migration_commands.use_connection(connection) as shared_cmds:
                assert shared_cmds.connection is connection
                await shared_cmds.stamp(revision="use_async_001")
            assert not connection.closed
            assert "connection" not in migration_commands.config.attributes
            tables = set(await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
            result = await connection.execute(text("SELECT version_num FROM alembic_versions"))
            assert {"use_async_items", "alembic_versions"} <= tables
            assert list(result.scalars().all()) == ["use_async_001"]
    finally:
        await engine.dispose()


@pytest.mark.aiosqlite
@pytest.mark.xdist_group("sqlite")
async def test_alembic_use_connection_async_check_and_merge(tmp_project_dir: Path) -> None:
    """Async ``use_connection()`` supports ``check()`` and ``merge()`` alongside forwarded options."""
    orm_registry = base.create_registry()
    sqlalchemy_config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        metadata=orm_registry.metadata,
    )
    base.metadata_registry.set(sqlalchemy_config.bind_key, orm_registry.metadata)
    engine = sqlalchemy_config.get_engine()

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        async with migration_commands.use_connection() as cmds:
            await cmds.init(directory="migrations")
            base_script = await cmds.revision(message="root", rev_id="merge_root")
            assert base_script is not None
            await cmds.revision(message="branch a", rev_id="merge_a", head="merge_root", splice=True)
            await cmds.revision(message="branch b", rev_id="merge_b", head="merge_root", splice=True)
            merged = await cmds.merge(revisions="heads", message="merge branches", rev_id="merge_head")
            assert merged is not None
            await cmds.upgrade(revision="head")
            await cmds.check()
    finally:
        await engine.dispose()


@pytest.mark.aiosqlite
@pytest.mark.xdist_group("sqlite")
async def test_alembic_use_connection_async_pooled_and_sync_inside_run_sync(tmp_project_dir: Path) -> None:
    """Pooled async engines stay usable in the same loop, and sync ``use_connection(sync_conn)`` works in ``run_sync``."""
    database = tmp_project_dir / "use_conn_pooled.db"
    sqlalchemy_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{database}",
        engine_config=EngineConfig(poolclass=AsyncAdaptedQueuePool, pool_size=1, max_overflow=0),
    )
    engine = sqlalchemy_config.get_engine()
    pool_before = engine.sync_engine.pool

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="pooled async ctx", rev_id="pool_ctx_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), "pool_ctx_items")

        async with migration_commands.use_connection() as cmds:
            await cmds.upgrade(revision="head")

        assert engine.sync_engine.pool is pool_before
        assert "connection" not in migration_commands.config.attributes

        def _sync_check(sync_conn: Connection) -> None:
            with migration_commands.use_connection(sync_conn) as sync_cmds:
                assert sync_cmds.config.attributes["connection"] is sync_conn
                sync_cmds.current()
            assert "connection" not in migration_commands.config.attributes

        async with engine.connect() as connection:
            await connection.run_sync(_sync_check)
            tables = set(await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
            result = await connection.execute(text("SELECT version_num FROM alembic_versions"))
            assert {"pool_ctx_items", "alembic_versions"} <= tables
            assert list(result.scalars().all()) == ["pool_ctx_001"]
    finally:
        await engine.dispose()


@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize(
    "async_mode",
    [
        pytest.param(False, id="sync", marks=[pytest.mark.sqlite, pytest.mark.integration]),
        pytest.param(True, id="async", marks=[pytest.mark.aiosqlite, pytest.mark.integration]),
    ],
)
async def test_alembic_use_connection_cleans_up_on_exception(tmp_project_dir: Path, async_mode: bool) -> None:
    """Exiting ``use_connection()`` on an exception must restore attributes and leave the pool healthy."""
    database = tmp_project_dir / f"use_conn_err_{async_mode}.db"
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if async_mode:
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{database}",
            engine_config=EngineConfig(poolclass=AsyncAdaptedQueuePool, pool_size=1, max_overflow=0),
        )
    else:
        sqlalchemy_config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{database}")

    engine = sqlalchemy_config.get_engine()

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="failing migration", rev_id="err_ctx_001")
        assert script is not None
        assert not isinstance(script, list)
        rev_path = Path(script.path)
        async_rev_path = AsyncPath(script.path)
        rev_original = await async_rev_path.read_text(encoding="utf-8")
        await async_rev_path.write_text(
            rev_original.replace(
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                (
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                    '    raise RuntimeError("boom in migration")'
                ),
            ),
            encoding="utf-8",
        )

        sentinel_prev = object()
        migration_commands.config.attributes["connection"] = sentinel_prev

        if async_mode:
            with pytest.raises(RuntimeError, match="boom in migration"):
                async with migration_commands.use_connection() as async_cmds:
                    await async_cmds.upgrade(revision="head")
            assert migration_commands.config.attributes["connection"] is sentinel_prev
            migration_commands.config.attributes.pop("connection")

            await async_rev_path.write_text(rev_original, encoding="utf-8")
            _add_create_table_to_revision(rev_path, "recovered_async_items")
            async with migration_commands.use_connection() as async_cmds:
                await async_cmds.upgrade(revision="head")
            assert "connection" not in migration_commands.config.attributes
            assert isinstance(engine, AsyncEngine)
            async with engine.connect() as conn:
                tables = set(await conn.run_sync(lambda sc: inspect(sc).get_table_names()))
                assert "recovered_async_items" in tables
        else:
            with pytest.raises(RuntimeError, match="boom in migration"):
                with migration_commands.use_connection() as sync_cmds:
                    sync_cmds.upgrade(revision="head")
            assert migration_commands.config.attributes["connection"] is sentinel_prev
            migration_commands.config.attributes.pop("connection")

            await async_rev_path.write_text(rev_original, encoding="utf-8")
            _add_create_table_to_revision(rev_path, "recovered_sync_items")
            with migration_commands.use_connection() as sync_cmds:
                sync_cmds.upgrade(revision="head")
            assert "connection" not in migration_commands.config.attributes
            assert isinstance(engine, Engine)
            with engine.connect() as conn:
                assert "recovered_sync_items" in set(inspect(conn).get_table_names())
    finally:
        if isinstance(engine, AsyncEngine):
            await engine.dispose()
        else:
            engine.dispose()


@pytest.mark.unit
async def test_alembic_use_connection_nested_and_reuse() -> None:
    """Nested contexts restore outer bindings and sequential reuse of a context object succeeds."""
    sync_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    sync_engine = sync_config.get_engine()
    async_config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    async_engine = async_config.get_engine()

    try:
        sync_cmds = commands.AlembicCommands(sync_config)
        sync_cmds.config.attributes["connection"] = None
        with sync_engine.connect() as outer_conn, sync_engine.connect() as inner_conn:
            with sync_cmds.use_connection(outer_conn):
                assert sync_cmds.config.attributes["connection"] is outer_conn
                with sync_cmds.use_connection(inner_conn):
                    assert sync_cmds.config.attributes["connection"] is inner_conn
                assert sync_cmds.config.attributes["connection"] is outer_conn
            assert "connection" in sync_cmds.config.attributes
            assert sync_cmds.config.attributes["connection"] is None
        sync_cmds.config.attributes.pop("connection")

        reusable_sync = sync_cmds.use_connection()
        with reusable_sync:
            assert isinstance(sync_cmds.config.attributes.get("connection"), Connection)
        assert "connection" not in sync_cmds.config.attributes
        with reusable_sync:
            assert isinstance(sync_cmds.config.attributes.get("connection"), Connection)
        assert "connection" not in sync_cmds.config.attributes

        async_cmds = commands.AlembicCommands(async_config)
        async with async_engine.connect() as outer_async, async_engine.connect() as inner_async:
            async with async_cmds.use_connection(outer_async) as outer_proxy:
                assert async_cmds.config.attributes["connection"] is outer_async.sync_connection
                async with async_cmds.use_connection(inner_async) as inner_proxy:
                    assert async_cmds.config.attributes["connection"] is inner_async.sync_connection
                    assert inner_proxy.connection is inner_async
                assert async_cmds.config.attributes["connection"] is outer_async.sync_connection
                assert outer_proxy.connection is outer_async
            assert "connection" not in async_cmds.config.attributes

        reusable_async = async_cmds.use_connection()
        async with reusable_async as first_proxy:
            assert async_cmds.config.attributes["connection"] is first_proxy.connection.sync_connection
        assert "connection" not in async_cmds.config.attributes
        async with reusable_async as second_proxy:
            assert async_cmds.config.attributes["connection"] is second_proxy.connection.sync_connection
            with pytest.raises(ImproperConfigurationError, match="after exiting"):
                await first_proxy.current()
        assert "connection" not in async_cmds.config.attributes
    finally:
        sync_engine.dispose()
        await async_engine.dispose()


@pytest.mark.unit
async def test_alembic_use_connection_validation_errors() -> None:
    """Invalid connection/engine combinations and re-entry raise ``ImproperConfigurationError``."""
    sync_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    sync_engine = sync_config.get_engine()
    async_config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    async_engine = async_config.get_engine()

    try:
        sync_cmds = commands.AlembicCommands(sync_config)
        async_cmds = commands.AlembicCommands(async_config)

        with pytest.raises(ImproperConfigurationError, match="Use 'async with' instead"):
            with async_cmds.use_connection():
                pass

        with pytest.raises(ImproperConfigurationError, match="Use 'with' instead"):
            async with sync_cmds.use_connection():
                pass

        with sync_engine.connect() as sync_conn:
            with pytest.raises(ImproperConfigurationError, match="Use 'with' instead"):
                async with async_cmds.use_connection(sync_conn):
                    pass

        closed_sync = sync_engine.connect()
        closed_sync.close()
        with pytest.raises(ImproperConfigurationError, match="closed SQLAlchemy Connection"):
            with sync_cmds.use_connection(closed_sync):
                pass

        with sync_engine.connect() as invalidated_sync:
            invalidated_sync.invalidate()
            with pytest.raises(ImproperConfigurationError, match="invalidated SQLAlchemy Connection"):
                with sync_cmds.use_connection(invalidated_sync):
                    pass

        with pytest.raises(ImproperConfigurationError, match="Expected a synchronous SQLAlchemy Connection"):
            with sync_cmds.use_connection("not-a-connection"):  # type: ignore[arg-type]
                pass

        async with async_engine.connect() as active_async:
            with pytest.raises(ImproperConfigurationError, match="Use 'async with' instead"):
                with sync_cmds.use_connection(active_async):
                    pass
        with pytest.raises(ImproperConfigurationError, match="closed SQLAlchemy AsyncConnection"):
            async with async_cmds.use_connection(active_async):
                pass

        async with async_engine.connect() as invalidated_async:
            await invalidated_async.invalidate()
            with pytest.raises(ImproperConfigurationError, match="invalidated SQLAlchemy AsyncConnection"):
                async with async_cmds.use_connection(invalidated_async):
                    pass

        unstarted_async = async_engine.connect()
        with pytest.raises(ImproperConfigurationError, match="has not been started"):
            async with async_cmds.use_connection(unstarted_async):
                pass

        with pytest.raises(ImproperConfigurationError, match="Expected an asynchronous SQLAlchemy AsyncConnection"):
            async with async_cmds.use_connection("not-a-connection"):  # type: ignore[arg-type]
                pass

        sync_ctx = sync_cmds.use_connection()
        with sync_ctx:
            with pytest.raises(ImproperConfigurationError, match="already active"):
                with sync_ctx:
                    pass
        assert "connection" not in sync_cmds.config.attributes

        async_ctx = async_cmds.use_connection()
        async with async_ctx:
            with pytest.raises(ImproperConfigurationError, match="already active"):
                async with async_ctx:
                    pass
        assert "connection" not in async_cmds.config.attributes

        sync_cmds.config.engine = None  # type: ignore[assignment]
        with pytest.raises(ImproperConfigurationError, match="not configured"):
            with sync_cmds.use_connection():
                pass

        async_cmds.config.engine = None  # type: ignore[assignment]
        with pytest.raises(ImproperConfigurationError, match="not configured"):
            async with async_cmds.use_connection():
                pass
    finally:
        sync_engine.dispose()
        await async_engine.dispose()


@pytest.mark.unit
async def test_alembic_use_connection_skips_commit_for_invalidated_managed_connection() -> None:
    """Exiting cleanly after a managed connection is invalidated must not raise ``PendingRollbackError``."""
    sync_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    sync_engine = sync_config.get_engine()
    async_config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    async_engine = async_config.get_engine()

    try:
        sync_cmds = commands.AlembicCommands(sync_config)
        with sync_cmds.use_connection():
            managed_sync = cast(Connection, sync_cmds.config.attributes["connection"])
            managed_sync.exec_driver_sql("SELECT 1")
            managed_sync.invalidate()
        assert "connection" not in sync_cmds.config.attributes

        async_cmds = commands.AlembicCommands(async_config)
        async with async_cmds.use_connection() as async_proxy:
            await async_proxy.connection.exec_driver_sql("SELECT 1")
            await async_proxy.connection.invalidate()
        assert "connection" not in async_cmds.config.attributes
    finally:
        sync_engine.dispose()
        await async_engine.dispose()


@pytest.mark.unit
@pytest.mark.parametrize(
    "method_name",
    [
        name
        for name, member in vars(commands.AlembicCommands).items()
        if not name.startswith("_") and callable(member) and name != "use_connection"
    ],
)
def test_async_alembic_commands_signature_parity(method_name: str) -> None:
    """Every ``AsyncAlembicCommands`` method mirrors ``AlembicCommands`` parameters and defaults."""
    sync_params = list(py_inspect.signature(getattr(commands.AlembicCommands, method_name)).parameters.values())
    async_params = list(py_inspect.signature(getattr(commands.AsyncAlembicCommands, method_name)).parameters.values())
    assert [(p.name, p.kind, p.default) for p in async_params] == [(p.name, p.kind, p.default) for p in sync_params]


@pytest.mark.parametrize(
    "driver",
    [
        pytest.param(
            "psycopg",
            marks=[pytest.mark.psycopg_sync, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
        pytest.param(
            "asyncpg",
            marks=[pytest.mark.asyncpg, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
        pytest.param(
            "psycopg_async",
            marks=[pytest.mark.psycopg_async, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
    ],
)
async def test_alembic_use_connection_postgres_startup_and_transactional_rollback(
    request: FixtureRequest,
    tmp_project_dir: Path,
    driver: str,
) -> None:
    """PostgreSQL ``use_connection()`` supports transactional rollback and pooled startup migrations."""
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if driver == "asyncpg":
        url = cast(str, request.getfixturevalue("postgres_asyncpg_url"))
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string=url,
            engine_config=EngineConfig(pool_size=1, max_overflow=0),
        )
    elif driver == "psycopg_async":
        url = cast(str, request.getfixturevalue("postgres_psycopg_url"))
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string=url,
            engine_config=EngineConfig(pool_size=1, max_overflow=0),
        )
    else:
        url = cast(str, request.getfixturevalue("postgres_psycopg_url"))
        sqlalchemy_config = SQLAlchemySyncConfig(
            connection_string=url,
            engine_config=EngineConfig(pool_size=1, max_overflow=0),
        )

    engine = sqlalchemy_config.get_engine()
    version_table = sqlalchemy_config.alembic_config.version_table_name
    table_name = "use_conn_pg_items"

    async def _cleanup() -> None:
        if isinstance(engine, AsyncEngine):
            async with engine.begin() as conn:
                await conn.execute(text(f"DROP TABLE IF EXISTS {table_name}"))
                await conn.execute(text(f"DROP TABLE IF EXISTS {version_table}"))
        else:
            with engine.begin() as conn:
                conn.execute(text(f"DROP TABLE IF EXISTS {table_name}"))
                conn.execute(text(f"DROP TABLE IF EXISTS {version_table}"))

    await _cleanup()

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="pg use connection", rev_id="pg_ctx_001")
        assert script is not None
        assert not isinstance(script, list)
        _add_create_table_to_revision(Path(script.path), table_name)

        def _abort_fixture() -> None:
            msg = "rollback fixture"
            raise RuntimeError(msg)

        if isinstance(engine, AsyncEngine):
            async_pool_before = engine.sync_engine.pool

            with pytest.raises(RuntimeError, match="rollback fixture"):
                async with engine.begin() as async_tx_conn:
                    async with migration_commands.use_connection(async_tx_conn) as async_cmds:
                        await async_cmds.upgrade(revision="head")
                    assert async_tx_conn.in_transaction()
                    inside_tables = set(await async_tx_conn.run_sync(lambda sc: inspect(sc).get_table_names()))
                    assert {table_name, version_table} <= inside_tables
                    _abort_fixture()

            assert "connection" not in migration_commands.config.attributes
            async with engine.connect() as async_conn:
                rolled_back_tables = set(await async_conn.run_sync(lambda sc: inspect(sc).get_table_names()))
                assert table_name not in rolled_back_tables
                assert version_table not in rolled_back_tables

            async with migration_commands.use_connection() as async_cmds:
                await async_cmds.upgrade(revision="head")

            assert engine.sync_engine.pool is async_pool_before
            assert "connection" not in migration_commands.config.attributes
            async with engine.connect() as async_conn:
                persisted_tables = set(await async_conn.run_sync(lambda sc: inspect(sc).get_table_names()))
                result = await async_conn.execute(text(f"SELECT version_num FROM {version_table}"))
                assert {table_name, version_table} <= persisted_tables
                assert list(result.scalars().all()) == ["pg_ctx_001"]
        else:
            sync_pool_before = engine.pool

            with pytest.raises(RuntimeError, match="rollback fixture"):
                with engine.begin() as sync_tx_conn:
                    with migration_commands.use_connection(sync_tx_conn) as sync_cmds:
                        sync_cmds.upgrade(revision="head")
                    assert sync_tx_conn.in_transaction()
                    assert {table_name, version_table} <= set(inspect(sync_tx_conn).get_table_names())
                    _abort_fixture()

            assert "connection" not in migration_commands.config.attributes
            with engine.connect() as sync_conn:
                rolled_back_tables = set(inspect(sync_conn).get_table_names())
                assert table_name not in rolled_back_tables
                assert version_table not in rolled_back_tables

            with migration_commands.use_connection() as sync_cmds:
                sync_cmds.upgrade(revision="head")

            assert engine.pool is sync_pool_before
            assert "connection" not in migration_commands.config.attributes
            with engine.connect() as sync_conn:
                persisted_tables = set(inspect(sync_conn).get_table_names())
                versions = list(sync_conn.execute(text(f"SELECT version_num FROM {version_table}")).scalars().all())
                assert {table_name, version_table} <= persisted_tables
                assert versions == ["pg_ctx_001"]
    finally:
        await _cleanup()
        if isinstance(engine, AsyncEngine):
            await engine.dispose()
        else:
            engine.dispose()


@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize(
    "async_mode",
    [
        pytest.param(False, id="sync", marks=[pytest.mark.sqlite, pytest.mark.integration]),
        pytest.param(True, id="async", marks=[pytest.mark.aiosqlite, pytest.mark.integration]),
    ],
)
@pytest.mark.parametrize("should_fail", [False, True], ids=["success", "error"])
def test_alembic_env_disposes_fallback_engine_when_config_engine_is_none(
    tmp_project_dir: Path,
    monkeypatch: MonkeyPatch,
    async_mode: bool,
    should_fail: bool,
) -> None:
    """Templates must still dispose engines they create locally when ``config.engine`` is ``None``."""
    database = tmp_project_dir / "fallback_dispose.db"
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if async_mode:
        sqlalchemy_config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{database}")
    else:
        sqlalchemy_config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{database}")

    engine = sqlalchemy_config.get_engine()
    dispose_calls = 0

    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")
        script = migration_commands.revision(message="fallback engine", rev_id="fallback_001")
        assert script is not None
        assert not isinstance(script, list)
        if should_fail:
            rev_path = Path(script.path)
            rev_path.write_text(
                rev_path.read_text(encoding="utf-8").replace(
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                    (
                        'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                        '    raise RuntimeError("fallback migration failed")'
                    ),
                ),
                encoding="utf-8",
            )
        migration_commands.config.engine = None  # type: ignore[assignment]

        created_engines: list[Engine | AsyncEngine] = []

        if async_mode:
            real_factory = sqlalchemy.ext.asyncio.async_engine_from_config
            original_async_dispose = AsyncEngine.dispose

            def _tracked_async_factory(*args: Any, **kwargs: Any) -> AsyncEngine:
                created = real_factory(*args, **kwargs)
                created_engines.append(created)
                return created

            async def _tracked_async_dispose(self: AsyncEngine, *args: Any, **kwargs: Any) -> None:
                nonlocal dispose_calls
                if self in created_engines:
                    dispose_calls += 1
                await original_async_dispose(self, *args, **kwargs)

            monkeypatch.setattr(sqlalchemy.ext.asyncio, "async_engine_from_config", _tracked_async_factory)
            monkeypatch.setattr(AsyncEngine, "dispose", _tracked_async_dispose)
        else:
            real_sync_factory = sqlalchemy.engine_from_config
            original_sync_dispose = Engine.dispose

            def _tracked_sync_factory(*args: Any, **kwargs: Any) -> Engine:
                created = real_sync_factory(*args, **kwargs)
                created_engines.append(created)
                return created

            def _tracked_sync_dispose(self: Engine, *args: Any, **kwargs: Any) -> None:
                nonlocal dispose_calls
                if self in created_engines:
                    dispose_calls += 1
                original_sync_dispose(self, *args, **kwargs)

            monkeypatch.setattr(sqlalchemy, "engine_from_config", _tracked_sync_factory)
            monkeypatch.setattr(Engine, "dispose", _tracked_sync_dispose)

        if should_fail:
            with pytest.raises(RuntimeError, match="fallback migration failed"):
                migration_commands.upgrade(revision="head")
        else:
            migration_commands.upgrade(revision="head")

        assert len(created_engines) == 1
        assert dispose_calls == 1
        if not should_fail:
            with sqlite3.connect(database) as connection:
                assert connection.execute("SELECT version_num FROM alembic_versions").fetchall() == [("fallback_001",)]
    finally:
        if isinstance(engine, AsyncEngine):
            asyncio.run(engine.dispose())
        else:
            engine.dispose()


@pytest.mark.unit
@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
def test_alembic_offline_sql_postgresql_is_transactional(tmp_project_dir: Path, async_mode: bool) -> None:
    """Offline PostgreSQL SQL output should keep DDL inside a single BEGIN/COMMIT block."""
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if async_mode:
        pytest.importorskip("asyncpg")
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string="postgresql+asyncpg://user:pass@localhost/db",
        )
    else:
        pytest.importorskip("psycopg")
        sqlalchemy_config = SQLAlchemySyncConfig(
            connection_string="postgresql+psycopg://user:pass@localhost/db",
        )

    migration_commands = commands.AlembicCommands(sqlalchemy_config)
    migration_commands.init(directory="migrations")
    script = migration_commands.revision(message="create offline table", rev_id="offline_tx_001")
    assert script is not None
    assert not isinstance(script, list)
    rev_path = Path(script.path)
    rev_source = rev_path.read_text(encoding="utf-8")
    assert "autocommit_block" not in rev_source
    rev_path.write_text(
        rev_source.replace(
            'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
            (
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                '    op.create_table("offline_tx_test", sa.Column("id", sa.Integer(), primary_key=True))'
            ),
        ),
        encoding="utf-8",
    )

    output = StringIO()
    migration_commands.config.output_buffer = output
    migration_commands.upgrade(sql=True)

    sql_output = output.getvalue()
    begin_idx = sql_output.index("BEGIN;")
    create_idx = sql_output.index("CREATE TABLE offline_tx_test")
    version_insert_idx = sql_output.index("INSERT INTO alembic_versions")
    commit_idx = sql_output.index("COMMIT;")

    assert begin_idx < create_idx < version_insert_idx < commit_idx
    assert "COMMIT;" not in sql_output[begin_idx:create_idx]


@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize(
    "async_mode",
    [
        pytest.param(False, id="sync", marks=[pytest.mark.sqlite, pytest.mark.integration]),
        pytest.param(True, id="async", marks=[pytest.mark.aiosqlite, pytest.mark.integration]),
    ],
)
def test_alembic_sqlite_data_migration_rolls_back_on_failure(tmp_project_dir: Path, async_mode: bool) -> None:
    """Data migrations in ``data_upgrades()`` should roll back atomically on failure."""
    database = tmp_project_dir / "dml_rollback.db"
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if async_mode:
        sqlalchemy_config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{database}")
    else:
        sqlalchemy_config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{database}")

    engine = sqlalchemy_config.get_engine()
    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")

        rev1 = migration_commands.revision(message="create items table", rev_id="dml_rev_001")
        assert rev1 is not None
        assert not isinstance(rev1, list)
        rev1_path = Path(rev1.path)
        rev1_path.write_text(
            rev1_path.read_text(encoding="utf-8").replace(
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                (
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                    '    op.create_table("tx_dml_items", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("name", sa.String(50), nullable=False))'
                ),
            ),
            encoding="utf-8",
        )
        migration_commands.upgrade(revision="head")

        rev2 = migration_commands.revision(message="failing data upgrade", rev_id="dml_rev_002")
        assert rev2 is not None
        assert not isinstance(rev2, list)
        rev2_path = Path(rev2.path)
        rev2_path.write_text(
            rev2_path.read_text(encoding="utf-8").replace(
                'def data_upgrades() -> None:\n    """Add any optional data upgrade migrations here!"""',
                (
                    'def data_upgrades() -> None:\n    """Add any optional data upgrade migrations here!"""\n'
                    "    op.execute(\"INSERT INTO tx_dml_items (id, name) VALUES (1, 'should_rollback')\")\n"
                    '    raise RuntimeError("data upgrade failed")'
                ),
            ),
            encoding="utf-8",
        )

        with pytest.raises(RuntimeError, match="data upgrade failed"):
            migration_commands.upgrade(revision="head")

        with sqlite3.connect(database) as connection:
            assert connection.execute("SELECT id, name FROM tx_dml_items").fetchall() == []
            assert connection.execute("SELECT version_num FROM alembic_versions").fetchall() == [("dml_rev_001",)]
    finally:
        if isinstance(engine, AsyncEngine):
            asyncio.run(engine.dispose())
        else:
            engine.dispose()


@pytest.mark.parametrize(
    "driver",
    [
        pytest.param(
            "psycopg",
            marks=[pytest.mark.psycopg_sync, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
        pytest.param(
            "asyncpg",
            marks=[pytest.mark.asyncpg, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
        pytest.param(
            "psycopg_async",
            marks=[pytest.mark.psycopg_async, pytest.mark.integration, pytest.mark.xdist_group("postgres")],
        ),
    ],
)
def test_alembic_postgres_ddl_rolls_back_on_failure(
    request: FixtureRequest,
    tmp_project_dir: Path,
    driver: str,
) -> None:
    """PostgreSQL DDL in ``upgrade()`` and ``downgrade()`` should roll back completely on error."""
    sqlalchemy_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig
    if driver == "asyncpg":
        url = cast(str, request.getfixturevalue("postgres_asyncpg_url"))
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string=url,
            engine_config=EngineConfig(poolclass=NullPool),
        )
    elif driver == "psycopg_async":
        url = cast(str, request.getfixturevalue("postgres_psycopg_url"))
        sqlalchemy_config = SQLAlchemyAsyncConfig(
            connection_string=url,
            engine_config=EngineConfig(poolclass=NullPool),
        )
    else:
        url = cast(str, request.getfixturevalue("postgres_psycopg_url"))
        sqlalchemy_config = SQLAlchemySyncConfig(
            connection_string=url,
            engine_config=EngineConfig(poolclass=NullPool),
        )

    engine = sqlalchemy_config.get_engine()
    version_table = sqlalchemy_config.alembic_config.version_table_name
    table_names = ("tx_pg_rollback_first", "tx_pg_rollback_second", "tx_pg_downgrade_keep")

    def _cleanup() -> None:
        if isinstance(engine, AsyncEngine):

            async def _drop_async() -> None:
                async with engine.begin() as conn:
                    for tbl in table_names:
                        await conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
                    await conn.execute(text(f"DROP TABLE IF EXISTS {version_table}"))
                await engine.dispose()

            asyncio.run(_drop_async())
        else:
            with engine.begin() as conn:
                for tbl in table_names:
                    conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
                conn.execute(text(f"DROP TABLE IF EXISTS {version_table}"))

    def _get_tables_and_versions() -> tuple[set[str], list[str]]:
        if isinstance(engine, AsyncEngine):

            async def _inspect_async() -> tuple[set[str], list[str]]:
                async with engine.connect() as conn:
                    existing_tables = set(await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names()))
                    versions: list[str] = []
                    if version_table in existing_tables:
                        result = await conn.execute(text(f"SELECT version_num FROM {version_table}"))
                        versions = list(result.scalars().all())
                await engine.dispose()
                return existing_tables, versions

            return asyncio.run(_inspect_async())
        with engine.connect() as conn:
            existing_tables = set(inspect(conn).get_table_names())
            versions = []
            if version_table in existing_tables:
                versions = list(conn.execute(text(f"SELECT version_num FROM {version_table}")).scalars().all())
            return existing_tables, versions

    _cleanup()
    try:
        migration_commands = commands.AlembicCommands(sqlalchemy_config)
        migration_commands.init(directory="migrations")

        rev_fail = migration_commands.revision(message="failing ddl upgrade", rev_id="pg_tx_fail_001")
        assert rev_fail is not None
        assert not isinstance(rev_fail, list)
        rev_fail_path = Path(rev_fail.path)
        rev_fail_source = rev_fail_path.read_text(encoding="utf-8")
        rev_fail_path.write_text(
            rev_fail_source.replace(
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                (
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                    '    op.create_table("tx_pg_rollback_first", sa.Column("id", sa.Integer(), primary_key=True))\n'
                    '    op.create_table("tx_pg_rollback_second", sa.Column("id", sa.Integer(), primary_key=True))\n'
                    '    op.execute("CREATE TABLE tx_pg_rollback_first (id INT)")'
                ),
            ),
            encoding="utf-8",
        )

        with pytest.raises(ProgrammingError):
            migration_commands.upgrade(revision="head")

        existing_tables, versions = _get_tables_and_versions()
        assert "tx_pg_rollback_first" not in existing_tables
        assert "tx_pg_rollback_second" not in existing_tables
        assert versions == []

        rev_fail_path.write_text(
            rev_fail_source.replace(
                'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n    pass',
                (
                    'def schema_upgrades() -> None:\n    """schema upgrade migrations go here."""\n'
                    '    op.create_table("tx_pg_rollback_first", sa.Column("id", sa.Integer(), primary_key=True))\n'
                    '    op.create_table("tx_pg_downgrade_keep", sa.Column("id", sa.Integer(), primary_key=True))'
                ),
            ).replace(
                'def schema_downgrades() -> None:\n    """schema downgrade migrations go here."""\n    pass',
                (
                    'def schema_downgrades() -> None:\n    """schema downgrade migrations go here."""\n'
                    '    op.drop_table("tx_pg_downgrade_keep")\n'
                    '    raise RuntimeError("downgrade failed")'
                ),
            ),
            encoding="utf-8",
        )

        migration_commands.upgrade(revision="head")
        existing_tables, versions = _get_tables_and_versions()
        assert "tx_pg_rollback_first" in existing_tables
        assert "tx_pg_downgrade_keep" in existing_tables
        assert versions == ["pg_tx_fail_001"]

        with pytest.raises(RuntimeError, match="downgrade failed"):
            migration_commands.downgrade(revision="base")

        existing_tables, versions = _get_tables_and_versions()
        assert "tx_pg_downgrade_keep" in existing_tables
        assert versions == ["pg_tx_fail_001"]
    finally:
        _cleanup()


async def test_alembic_init(alembic_commands: commands.AlembicCommands, tmp_project_dir: Path) -> None:
    alembic_commands.init(directory=f"{tmp_project_dir}/migrations/")
    expected_dirs = [f"{tmp_project_dir}/migrations/", f"{tmp_project_dir}/migrations/versions"]
    expected_files = [f"{tmp_project_dir}/migrations/env.py", f"{tmp_project_dir}/migrations/script.py.mako"]
    for dir in expected_dirs:
        assert await async_(Path(dir).is_dir)()
    for file in expected_files:
        assert await async_(Path(file).is_file)()


async def test_alembic_init_renders_postgres_enum_import(
    alembic_commands: commands.AlembicCommands, tmp_project_dir: Path
) -> None:
    """The generated ``env.py`` should opt into PostgreSQL enum autogenerate support.

    See https://github.com/litestar-org/advanced-alchemy/issues/492.
    """
    alembic_commands.init(directory=f"{tmp_project_dir}/migrations/")
    env_contents = await async_(Path(f"{tmp_project_dir}/migrations/env.py").read_text)()
    assert 'importlib.import_module("alembic_postgresql_enum")' in env_contents
    assert 'if config.db_url.startswith("postgresql"):' in env_contents
    assert "contextlib.suppress(ModuleNotFoundError)" in env_contents


async def test_alembic_init_already(alembic_commands: commands.AlembicCommands, tmp_project_dir: Path) -> None:
    alembic_commands.init(directory=f"{tmp_project_dir}/migrations/")
    expected_dirs = [f"{tmp_project_dir}/migrations/", f"{tmp_project_dir}/migrations/versions"]
    expected_files = [f"{tmp_project_dir}/migrations/env.py", f"{tmp_project_dir}/migrations/script.py.mako"]
    for dir in expected_dirs:
        assert await async_(Path(dir).is_dir)()
    for file in expected_files:
        assert await async_(Path(file).is_file)()
    with pytest.raises(CommandError):
        alembic_commands.init(directory=f"{tmp_project_dir}/migrations/")


async def test_drop_all(
    alembic_commands: commands.AlembicCommands,
    any_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig,
    capfd: CaptureFixture[str],
) -> None:
    from examples.litestar.litestar_repo_only import app

    await maybe_async(any_config.create_all_metadata(app))
    if isinstance(any_config, SQLAlchemySyncConfig):
        assert any_config.metadata
        any_config.metadata.create_all(any_config.get_engine())
    else:
        async with any_config.get_engine().begin() as conn:
            assert any_config.metadata
            await conn.run_sync(any_config.metadata.create_all)

    await drop_all(
        alembic_commands.config.engine,
        alembic_commands.config.version_table_name,
        base.metadata_registry.get(alembic_commands.config.bind_key),
    )
    SchemaManager.invalidate(any_config.get_engine())
    result = capfd.readouterr()
    assert "Successfully dropped all objects" in result.out


class _DumpBase(base.CommonTableAttributes, mixins.UUIDPrimaryKey, DeclarativeBase):
    registry = base.create_registry()


class DumpAuthorModel(_DumpBase):
    name: Mapped[str] = mapped_column(String(10))
    books: Mapped[list[DumpBookModel]] = relationship(lazy="joined", viewonly=True)


class DumpBookModel(_DumpBase):
    title: Mapped[str] = mapped_column(String(10))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("dump_author_model.id"))
    author: Mapped[DumpAuthorModel] = relationship(lazy="joined", innerjoin=True, viewonly=True)


_AUTHORS = [
    {"id": "00000000-0000-0000-0000-000000000001", "name": "alice"},
    {"id": "00000000-0000-0000-0000-000000000002", "name": "bob"},
    {"id": "00000000-0000-0000-0000-000000000003", "name": "carol"},
]
_BOOKS = [
    {
        "id": "00000000-0000-0000-0000-000000000011",
        "title": "red",
        "author_id": "00000000-0000-0000-0000-000000000001",
    },
    {
        "id": "00000000-0000-0000-0000-000000000012",
        "title": "green",
        "author_id": "00000000-0000-0000-0000-000000000001",
    },
    {
        "id": "00000000-0000-0000-0000-000000000013",
        "title": "blue",
        "author_id": "00000000-0000-0000-0000-000000000002",
    },
]


async def _seed_dump_models(config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig) -> None:
    authors = [DumpAuthorModel(id=UUID(row["id"]), name=row["name"]) for row in _AUTHORS]
    books = [DumpBookModel(id=UUID(row["id"]), title=row["title"], author_id=UUID(row["author_id"])) for row in _BOOKS]
    if isinstance(config, SQLAlchemySyncConfig):
        engine = config.get_engine()
        _DumpBase.metadata.drop_all(engine)
        _DumpBase.metadata.create_all(engine)
        with config.get_session() as session:
            session.add_all(authors)
            session.flush()
            session.add_all(books)
            session.commit()
    else:
        async_engine = config.get_engine()
        async with async_engine.begin() as conn:
            await conn.run_sync(_DumpBase.metadata.drop_all)
            await conn.run_sync(_DumpBase.metadata.create_all)
        async with config.get_session() as session:
            session.add_all(authors)
            await session.flush()
            session.add_all(books)
            await session.commit()


async def _drop_dump_models(config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig) -> None:
    if isinstance(config, SQLAlchemySyncConfig):
        _DumpBase.metadata.drop_all(config.get_engine())
    else:
        async with config.get_engine().begin() as conn:
            await conn.run_sync(_DumpBase.metadata.drop_all)


@pytest.fixture(
    params=[
        pytest.param(
            ("sqlite_engine", True),
            marks=[
                pytest.mark.sqlite,
                pytest.mark.integration,
                pytest.mark.xdist_group("sqlite"),
            ],
        ),
        pytest.param(
            ("aiosqlite_engine", True),
            marks=[
                pytest.mark.aiosqlite,
                pytest.mark.integration,
                pytest.mark.xdist_group("sqlite"),
            ],
        ),
        pytest.param(
            ("aiosqlite_engine", False),
            marks=[
                pytest.mark.aiosqlite,
                pytest.mark.integration,
                pytest.mark.xdist_group("sqlite"),
            ],
        ),
    ],
    ids=["sqlite", "aiosqlite-stream", "aiosqlite-buffered"],
)
def sqlite_dump_config(
    request: FixtureRequest, monkeypatch: MonkeyPatch
) -> Generator[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig, None, None]:
    engine_fixture, supports_cursors = cast("tuple[str, bool]", request.param)
    engine = request.getfixturevalue(engine_fixture)
    orm_registry = base.create_registry()
    if isinstance(engine, AsyncEngine):
        if not supports_cursors:
            monkeypatch.setattr(engine.sync_engine.dialect, "supports_server_side_cursors", False)
        yield SQLAlchemyAsyncConfig(
            engine_instance=engine,
            session_maker=async_sessionmaker(bind=engine, expire_on_commit=False),
            metadata=orm_registry.metadata,
        )
    else:
        yield SQLAlchemySyncConfig(
            engine_instance=engine,
            session_maker=sessionmaker(bind=engine, expire_on_commit=False),
            metadata=orm_registry.metadata,
        )


async def test_dump_tables(
    any_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig,
    capfd: CaptureFixture[str],
    tmp_project_dir: Path,
) -> None:
    await _seed_dump_models(any_config)
    try:
        await dump_tables(
            tmp_project_dir,
            any_config.get_session(),
            [DumpAuthorModel, DumpBookModel],
        )
    finally:
        await _drop_dump_models(any_config)
    result = capfd.readouterr()
    assert "Dumping table 'dump_author_model'" in result.out
    assert "Dumping table 'dump_book_model'" in result.out
    assert f"Wrote {tmp_project_dir / 'dump_author_model.json'}" in result.out
    assert sorted([p.name async for p in AsyncPath(tmp_project_dir).iterdir()]) == [
        "dump_author_model.json",
        "dump_book_model.json",
    ]
    assert sorted(open_fixture_sync(tmp_project_dir, "dump_author_model"), key=itemgetter("id")) == _AUTHORS
    assert sorted(open_fixture_sync(tmp_project_dir, "dump_book_model"), key=itemgetter("id")) == _BOOKS


@pytest.mark.parametrize(
    ("dump_kwargs", "author_files", "book_files"),
    [
        ({}, ["dump_author_model.json"], ["dump_book_model.json"]),
        ({"file_format": "jsonl"}, ["dump_author_model.jsonl"], ["dump_book_model.jsonl"]),
        (
            {"file_format": "jsonl", "compression": "gzip"},
            ["dump_author_model.jsonl.gz"],
            ["dump_book_model.jsonl.gz"],
        ),
        (
            {"file_format": "csv", "compression": "zip"},
            ["dump_author_model.csv.zip"],
            ["dump_book_model.csv.zip"],
        ),
        (
            {"compression": "gzip", "max_records": 2},
            ["dump_author_model.001.json.gz", "dump_author_model.002.json.gz"],
            ["dump_book_model.001.json.gz", "dump_book_model.002.json.gz"],
        ),
        (
            {"file_format": "jsonl", "max_records": 1, "batch_size": 1},
            ["dump_author_model.001.jsonl", "dump_author_model.002.jsonl", "dump_author_model.003.jsonl"],
            ["dump_book_model.001.jsonl", "dump_book_model.002.jsonl", "dump_book_model.003.jsonl"],
        ),
        (
            {"file_format": "jsonl", "max_bytes": 200},
            ["dump_author_model.001.jsonl", "dump_author_model.002.jsonl"],
            ["dump_book_model.001.jsonl", "dump_book_model.002.jsonl", "dump_book_model.003.jsonl"],
        ),
    ],
    ids=[
        "default-json",
        "jsonl",
        "jsonl-gzip",
        "csv-zip",
        "json-gzip-max-records-2",
        "jsonl-max-records-1-batch-1",
        "jsonl-max-bytes-200",
    ],
)
async def test_dump_tables_fixture_options(
    sqlite_dump_config: SQLAlchemySyncConfig | SQLAlchemyAsyncConfig,
    capfd: CaptureFixture[str],
    tmp_project_dir: Path,
    dump_kwargs: dict[str, Any],
    author_files: list[str],
    book_files: list[str],
) -> None:
    await _seed_dump_models(sqlite_dump_config)
    try:
        await dump_tables(
            tmp_project_dir,
            sqlite_dump_config.get_session(),
            [DumpAuthorModel, DumpBookModel],
            **dump_kwargs,
        )
    finally:
        await _drop_dump_models(sqlite_dump_config)
    result = capfd.readouterr()
    expected_files = author_files + book_files
    assert sorted([p.name async for p in AsyncPath(tmp_project_dir).iterdir()]) == sorted(expected_files)
    assert all(f"Wrote {tmp_project_dir / name}" in result.out for name in expected_files)
    assert open_fixture_sync(tmp_project_dir, "dump_author_model") == _AUTHORS
    assert open_fixture_sync(tmp_project_dir, "dump_book_model") == _BOOKS
    if not dump_kwargs:
        author_text = await AsyncPath(tmp_project_dir / "dump_author_model.json").read_text(encoding="utf-8")
        assert author_text.startswith("[\n{")
        assert author_text.endswith("}\n]\n")
        assert author_text.count(",\n") == 2
    if "max_bytes" in dump_kwargs:
        assert all(
            [
                (await AsyncPath(tmp_project_dir / name).stat()).st_size <= dump_kwargs["max_bytes"]
                for name in expected_files
            ]
        )


@pytest.mark.unit
async def test_dump_tables_rejects_invalid_batch_size(tmp_project_dir: Path) -> None:
    out_dir = tmp_project_dir / "out"
    with pytest.raises(ValueError, match="batch_size must be at least 1, got 0"):
        await dump_tables(out_dir, MagicMock(), [], batch_size=0)
    assert not out_dir.exists()


"""
async def test_alembic_revision(alembic_commands: commands.AlembicCommands, tmp_project_dir: Path) -> None:
    alembic_commands.init(directory=f"{tmp_project_dir}/migrations/")
    alembic_commands.revision(message="test", autogenerate=True)


async def test_alembic_upgrade(alembic_commands: commands.AlembicCommands, tmp_project_dir: Path) -> None:
    alembic_commands.init(directory=f"{tmp_project_dir}/migrations/")
    alembic_commands.revision(message="test", autogenerate=True)
    alembic_commands.upgrade(revision="head")
"""

"""Integration tests for Litestar store extensions.

These tests run against actual database instances to verify that store implementations
work correctly across all supported database backends.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Union

import pytest
import time_machine
from litestar.exceptions import ImproperlyConfiguredException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from advanced_alchemy.extensions.litestar.plugins.init.config.asyncio import SQLAlchemyAsyncConfig
from advanced_alchemy.extensions.litestar.plugins.init.config.sync import SQLAlchemySyncConfig
from advanced_alchemy.extensions.litestar.store import SQLAlchemyStore, StoreModelMixin
from advanced_alchemy.types import DateTimeUTC
from tests.integration.helpers import async_clean_tables, clean_tables

if TYPE_CHECKING:
    from sqlalchemy import Engine

pytestmark = [
    pytest.mark.integration,
]


_store_model_cache: dict[str, type] = {}


@pytest.fixture(scope="session")
def store_model_class(request: pytest.FixtureRequest) -> type[StoreModelMixin]:
    """Create store model class once per session/worker.

    This fixture creates a unique model class per pytest session or xdist worker
    to prevent metadata conflicts while allowing table reuse across tests.
    """
    # Get worker ID for xdist parallel execution
    worker_id = getattr(request.config, "workerinput", {}).get("workerid", "master")
    cache_key = f"store_{worker_id}"

    if cache_key not in _store_model_cache:

        class TestStoreBase(DeclarativeBase):
            pass

        class IntegrationTestStoreModel(StoreModelMixin, TestStoreBase):
            """Test store model for integration tests."""

            __tablename__ = f"integration_test_store_{worker_id}"

        _store_model_cache[cache_key] = IntegrationTestStoreModel

    return _store_model_cache[cache_key]


@pytest.fixture
def store_tables_setup(
    engine: Engine, store_model_class: type[StoreModelMixin]
) -> Generator[type[StoreModelMixin], None, None]:
    """Create store tables for each test run but reuse model classes.

    Tables are created per database engine type but model classes are cached
    to prevent recreation. Fast data cleanup is used between individual tests.
    """
    # Skip for Spanner and CockroachDB - table conflicts with BigInt models
    # Skip for MSSQL - doesn't support random() function used in store backends
    dialect_name = getattr(engine.dialect, "name", "")
    if dialect_name == "spanner+spanner":
        pytest.skip("Spanner doesn't support direct UNIQUE constraints creation")
    if dialect_name.startswith("cockroach"):
        pytest.skip("CockroachDB has table conflicts with BigInt models")

    # Skip table creation for mock engines
    if dialect_name != "mock":
        store_model_class.metadata.create_all(engine)

    yield store_model_class

    # Clean up tables at end of test run for this engine
    if getattr(engine.dialect, "name", "") != "mock":
        store_model_class.metadata.drop_all(engine, checkfirst=True)


@pytest.fixture
async def async_store_tables_setup(
    async_engine: AsyncEngine, store_model_class: type[StoreModelMixin]
) -> AsyncGenerator[type[StoreModelMixin], None]:
    """Create async store tables for each test run but reuse model classes.

    Tables are created per database engine type but model classes are cached
    to prevent recreation. Fast data cleanup is used between individual tests.
    """
    # Skip for Spanner and CockroachDB - table conflicts with BigInt models
    # Skip for MSSQL - doesn't support random() function used in store backends
    dialect_name = getattr(async_engine.dialect, "name", "")
    if dialect_name == "spanner+spanner":
        pytest.skip("Spanner doesn't support direct UNIQUE constraints creation")
    if dialect_name.startswith("cockroach"):
        pytest.skip("CockroachDB has table conflicts with BigInt models")

    # Skip table creation for mock engines
    if dialect_name != "mock":
        async with async_engine.begin() as conn:
            await conn.run_sync(store_model_class.metadata.create_all)

    yield store_model_class

    # Clean up tables at end of test run for this engine
    if getattr(async_engine.dialect, "name", "") != "mock":
        async with async_engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: store_model_class.metadata.drop_all(sync_conn, checkfirst=True))


@pytest.fixture
def test_store_model(
    store_tables_setup: type[StoreModelMixin], engine: Engine
) -> Generator[type[StoreModelMixin], None, None]:
    """Per-test fixture with fast data cleanup.

    This fixture provides the store model class and ensures data cleanup
    between tests without recreating tables.
    """
    model_class = store_tables_setup
    yield model_class

    # Fast data-only cleanup between tests
    if getattr(engine.dialect, "name", "") != "mock":
        clean_tables(engine, model_class.metadata)


@pytest.fixture
async def async_test_store_model(
    async_store_tables_setup: type[StoreModelMixin], async_engine: AsyncEngine
) -> AsyncGenerator[type[StoreModelMixin], None]:
    """Per-test async fixture with fast data cleanup.

    This fixture provides the store model class and ensures data cleanup
    between tests without recreating tables.
    """
    model_class = async_store_tables_setup
    yield model_class

    # Fast data-only cleanup between tests
    if getattr(async_engine.dialect, "name", "") != "mock":
        await async_clean_tables(async_engine, model_class.metadata)


# Store fixtures
@pytest.fixture
def sync_store_config(engine: Engine) -> SQLAlchemySyncConfig:
    """Create sync config with test engine."""
    return SQLAlchemySyncConfig(
        engine_instance=engine,
        session_dependency_key="db_session",
    )


@pytest.fixture
async def async_store_config(async_engine: AsyncEngine) -> SQLAlchemyAsyncConfig:
    """Create async config with test engine."""
    return SQLAlchemyAsyncConfig(
        engine_instance=async_engine,
        session_dependency_key="db_session",
    )


@pytest.fixture
def sync_store(sync_store_config: SQLAlchemySyncConfig, test_store_model: type[StoreModelMixin]) -> SQLAlchemyStore:
    """Create sync store."""
    return SQLAlchemyStore(config=sync_store_config, model=test_store_model, namespace="test")


@pytest.fixture
def async_store(
    async_store_config: SQLAlchemyAsyncConfig, async_test_store_model: type[StoreModelMixin]
) -> SQLAlchemyStore:
    """Create async store."""
    return SQLAlchemyStore(config=async_store_config, model=async_test_store_model, namespace="test")


# Legacy database setup fixtures - now no-ops since tables are session-scoped
@pytest.fixture
def setup_sync_database() -> Generator[None, None, None]:
    """Legacy fixture - tables are now session-scoped, no setup needed."""
    yield


@pytest.fixture
async def setup_async_database() -> AsyncGenerator[None, None]:
    """Legacy fixture - tables are now session-scoped, no setup needed."""
    yield


# Store Tests
async def test_async_store_complete_lifecycle(
    async_store: SQLAlchemyStore,
    setup_async_database: None,
) -> None:
    """Test complete store lifecycle: set, get, update, delete."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = async_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    key = "test_key"
    original_value = "test_value"
    updated_value = "updated_value"
    expires_in = 3600

    # Set value
    await async_store.set(key, original_value, expires_in=expires_in)

    # Get value
    result = await async_store.get(key)
    assert result == original_value.encode()

    # Update value
    await async_store.set(key, updated_value, expires_in=expires_in)

    # Verify update
    result = await async_store.get(key)
    assert result == updated_value.encode()

    # Check expiration time
    expires_time = await async_store.expires_in(key)
    assert expires_time is not None
    assert expires_time > 3500  # Should be close to 3600 seconds

    # Delete value
    await async_store.delete(key)

    # Verify deletion
    result = await async_store.get(key)
    assert result is None


async def test_sync_store_complete_lifecycle(
    sync_store: SQLAlchemyStore,
    setup_sync_database: None,
) -> None:
    """Test complete store lifecycle with sync store."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = sync_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    key = "sync_key"
    original_value = "sync_value"
    updated_value = "sync_updated"
    expires_in = 3600

    # Set value
    await sync_store.set(key, original_value, expires_in=expires_in)

    # Get value
    result = await sync_store.get(key)
    assert result == original_value.encode()

    # Update value
    await sync_store.set(key, updated_value, expires_in=expires_in)

    # Verify update
    result = await sync_store.get(key)
    assert result == updated_value.encode()

    # Check expiration time
    expires_time = await sync_store.expires_in(key)
    assert expires_time is not None
    assert expires_time > 3500  # Should be close to 3600 seconds

    # Delete value
    await sync_store.delete(key)

    # Verify deletion
    result = await sync_store.get(key)
    assert result is None


async def test_async_store_delete_all(
    async_store: SQLAlchemyStore,
    setup_async_database: None,
) -> None:
    """Test deletion of all store entries."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = async_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    # Set multiple values
    keys = ["key1", "key2", "key3"]
    for key in keys:
        await async_store.set(key, f"value_{key}", expires_in=3600)

    # Verify they exist
    for key in keys:
        result = await async_store.get(key)
        assert result == f"value_{key}".encode()

    # Delete all
    await async_store.delete_all()

    # Verify all deleted
    for key in keys:
        result = await async_store.get(key)
        assert result is None


async def test_sync_store_delete_all(
    sync_store: SQLAlchemyStore,
    setup_sync_database: None,
) -> None:
    """Test deletion of all store entries with sync store."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = sync_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    # Set multiple values
    keys = ["sync_key1", "sync_key2", "sync_key3"]
    for key in keys:
        await sync_store.set(key, f"sync_value_{key}", expires_in=3600)

    # Verify they exist
    for key in keys:
        result = await sync_store.get(key)
        assert result == f"sync_value_{key}".encode()

    # Delete all
    await sync_store.delete_all()

    # Verify all deleted
    for key in keys:
        result = await sync_store.get(key)
        assert result is None


async def test_store_with_namespace(
    async_store: SQLAlchemyStore,
    setup_async_database: None,
) -> None:
    """Test store namespace functionality."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = async_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    # Create namespaced store
    namespaced_store = async_store.with_namespace("sub")
    assert namespaced_store.namespace == "test_sub"

    # Set value in original store
    await async_store.set("key", "original", expires_in=3600)

    # Set value in namespaced store
    await namespaced_store.set("key", "namespaced", expires_in=3600)

    # Verify both values exist independently
    original_result = await async_store.get("key")
    namespaced_result = await namespaced_store.get("key")

    assert original_result == b"original"
    assert namespaced_result == b"namespaced"


async def test_store_exists_functionality(
    async_store: SQLAlchemyStore,
    setup_async_database: None,
) -> None:
    """Test store exists functionality."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = async_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    key = "exists_test"
    value = "test_exists_value"

    # Key should not exist initially
    assert await async_store.exists(key) is False

    # Set value
    await async_store.set(key, value, expires_in=3600)

    # Key should exist now
    assert await async_store.exists(key) is True

    # Delete key
    await async_store.delete(key)

    # Key should not exist anymore
    assert await async_store.exists(key) is False


async def test_store_database_upsert_integration(
    async_store: SQLAlchemyStore,
    setup_async_database: None,
) -> None:
    """Test that store correctly uses upsert operations internally."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = async_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    key = "upsert_test_key"
    value1 = "initial_value"
    value2 = "updated_value"
    expires_in = 3600

    # First set - should insert
    await async_store.set(key, value1, expires_in=expires_in)

    # Verify insert
    result = await async_store.get(key)
    assert result == value1.encode()

    # Second set - should update using upsert
    await async_store.set(key, value2, expires_in=expires_in)

    # Verify update
    result = await async_store.get(key)
    assert result == value2.encode()

    # Verify only one record exists in the store
    engine = async_store._config.engine_instance
    model = async_store._model

    if isinstance(engine, AsyncEngine):
        # Async engine
        async_session_factory = async_sessionmaker(bind=engine)
        async with async_session_factory() as session:
            count_result = await session.execute(
                select(func.count()).select_from(model).where(model.key == key, model.namespace == "test")
            )
            count = count_result.scalar()
            assert count == 1
    else:
        # Sync engine
        session_factory = sessionmaker(bind=engine)
        with session_factory() as session:
            count = session.scalar(
                select(func.count()).select_from(model).where(model.key == key, model.namespace == "test")
            )
            assert count == 1


async def test_store_renew_functionality(
    async_store: SQLAlchemyStore,
    setup_async_database: None,
) -> None:
    """Test store renew functionality."""

    # Skip mock engines - integration tests should test real databases
    engine_instance = async_store._config.engine_instance
    if engine_instance is not None and getattr(engine_instance.dialect, "name", "") == "mock":
        pytest.skip("Mock engine cannot test real database operations")

    key = "renew_test"
    value = "test_renew_value"
    initial_expires_in = 3600
    renew_for = 7200

    # Set value with initial expiration
    await async_store.set(key, value, expires_in=initial_expires_in)

    # Get value with renewal
    result = await async_store.get(key, renew_for=renew_for)
    assert result == value.encode()

    # Check that expiration was extended
    expires_time = await async_store.expires_in(key)
    assert expires_time is not None
    assert expires_time > 6000  # Should be close to 7200 seconds (renewed time)


class _CleanupStoreModel(StoreModelMixin):
    __tablename__ = "cleanup_store"

    expires_at: Mapped[Optional[dt.datetime]] = mapped_column(  # type: ignore[assignment]
        DateTimeUTC(), nullable=True, index=True
    )


@pytest.fixture(params=["sync", "async"])
async def cleanup_config(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncGenerator[Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig], None]:
    config: Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig]
    if request.param == "async":
        config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{tmp_path / 'store.db'}")
        async with config.get_engine().begin() as connection:
            await connection.run_sync(_CleanupStoreModel.__table__.create)
        yield config
        await config.get_engine().dispose()
    else:
        config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{tmp_path / 'store.db'}")
        _CleanupStoreModel.__table__.create(config.get_engine())
        yield config
        config.get_engine().dispose()


@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize("namespace", ["LITESTAR", "sessions", "sessions_nested"])
async def test_delete_expired_preserves_other_entries(
    cleanup_config: Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig], namespace: str
) -> None:
    now = dt.datetime(2026, 9, 7, tzinfo=dt.timezone.utc)
    rows = [
        _CleanupStoreModel(
            key="expired", namespace=namespace, value=b"expired", expires_at=now - dt.timedelta(seconds=1)
        ),
        _CleanupStoreModel(key="boundary", namespace=namespace, value=b"boundary", expires_at=now),
        _CleanupStoreModel(key="live", namespace=namespace, value=b"live", expires_at=now + dt.timedelta(hours=1)),
        _CleanupStoreModel(key="permanent", namespace=namespace, value=b"permanent", expires_at=None),
        _CleanupStoreModel(key="other", namespace="other", value=b"other", expires_at=now),
        _CleanupStoreModel(key="nested", namespace=f"{namespace}_child", value=b"nested", expires_at=now),
    ]
    if isinstance(cleanup_config, SQLAlchemyAsyncConfig):
        async with cleanup_config.get_session() as session:
            session.add_all(rows)
            await session.commit()
    else:
        with cleanup_config.get_session() as session:
            session.add_all(rows)
            session.commit()

    store = SQLAlchemyStore(config=cleanup_config, model=_CleanupStoreModel, namespace=namespace)
    with time_machine.travel(now, tick=False):
        await store.delete_expired()
        await store.delete_expired()

    statement = select(_CleanupStoreModel.key)
    if isinstance(cleanup_config, SQLAlchemyAsyncConfig):
        async with cleanup_config.get_session() as session:
            remaining_keys = set((await session.execute(statement)).scalars())
    else:
        with cleanup_config.get_session() as session:
            remaining_keys = set(session.execute(statement).scalars())
    assert remaining_keys == {"live", "permanent", "other", "nested"}


@pytest.mark.xdist_group("sqlite")
async def test_delete_expired_requires_namespace(
    cleanup_config: Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig],
) -> None:
    store = SQLAlchemyStore(config=cleanup_config, model=_CleanupStoreModel, namespace=None)
    with pytest.raises(ImproperlyConfiguredException, match="No namespace configured"):
        await store.delete_expired()


@pytest.mark.xdist_group("sqlite")
@pytest.mark.parametrize(
    "expires_in",
    [0, dt.timedelta(0), -5, dt.timedelta(seconds=-5)],
    ids=["zero-int", "zero-timedelta", "negative-int", "negative-timedelta"],
)
async def test_set_expires_in_zero_expires_immediately(
    cleanup_config: Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig],
    expires_in: Union[int, dt.timedelta],
) -> None:
    """Verify zero and negative expires_in expire immediately and clear existing live entries."""
    now = dt.datetime(2026, 12, 8, 12, 0, 0, tzinfo=dt.timezone.utc)
    store = SQLAlchemyStore(config=cleanup_config, model=_CleanupStoreModel, namespace="LITESTAR")

    with time_machine.travel(now, tick=False):
        await store.set("fresh", b"value", expires_in=expires_in)
        assert await store.get("fresh") is None
        assert await store.exists("fresh") is False
        assert await store.expires_in("fresh") is None

        await store.set("existing", b"live", expires_in=3600)
        assert await store.get("existing") == b"live"

        await store.set("existing", b"expired", expires_in=expires_in)
        assert await store.get("existing") is None
        assert await store.exists("existing") is False
        assert await store.expires_in("existing") is None

    statement = select(_CleanupStoreModel.key)
    if isinstance(cleanup_config, SQLAlchemyAsyncConfig):
        async with cleanup_config.get_session() as session:
            remaining_keys = set((await session.execute(statement)).scalars())
    else:
        with cleanup_config.get_session() as session:
            remaining_keys = set(session.execute(statement).scalars())
    assert remaining_keys == set()


@pytest.mark.xdist_group("sqlite")
async def test_store_empty_bytes_roundtrip(
    cleanup_config: Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig],
) -> None:
    """Verify empty bytes can be stored and retrieved on both sync and async stores."""
    store = SQLAlchemyStore(config=cleanup_config, model=_CleanupStoreModel, namespace="LITESTAR")
    await store.set("empty", b"", expires_in=60)
    assert await store.get("empty") == b""
    assert await store.exists("empty") is True


@pytest.mark.xdist_group("sqlite")
async def test_store_none_expiration_stays_null_and_survives_renew_and_cleanup(
    cleanup_config: Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig],
) -> None:
    """Verify expires_in=None stores NULL expires_at, survives delete_expired(), and is unchanged on renew_for."""
    store = SQLAlchemyStore(config=cleanup_config, model=_CleanupStoreModel, namespace="LITESTAR")
    now = dt.datetime(2026, 12, 8, 12, 0, 0, tzinfo=dt.timezone.utc)

    with time_machine.travel(now, tick=False):
        await store.set("perm", b"keep", expires_in=None)
        assert await store.get("perm") == b"keep"
        assert await store.get("perm", renew_for=600) == b"keep"
        assert await store.expires_in("perm") is None
        await store.delete_expired()
        assert await store.get("perm") == b"keep"

    statement = select(_CleanupStoreModel.expires_at).where(_CleanupStoreModel.key == "perm")
    if isinstance(cleanup_config, SQLAlchemyAsyncConfig):
        async with cleanup_config.get_session() as session:
            stored_expires_at = (await session.execute(statement)).scalar_one()
    else:
        with cleanup_config.get_session() as session:
            stored_expires_at = session.execute(statement).scalar_one()
    assert stored_expires_at is None

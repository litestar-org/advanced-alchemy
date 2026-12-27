"""Unit tests for RoutingAsyncSession.

Tests the async session wrapper for routing.
Note: Some tests are limited because RoutingAsyncSession initialization
requires special handling that doesn't work well with simple mocks.
Full integration tests are in test_routing_maker.py.
"""

from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Mapped, mapped_column

from advanced_alchemy.base import UUIDAuditBase
from advanced_alchemy.config.routing import RoutingConfig
from advanced_alchemy.repository import SQLAlchemyAsyncRepository
from advanced_alchemy.routing import RoutingAsyncSessionMaker
from advanced_alchemy.routing.selectors import RoundRobinSelector
from advanced_alchemy.routing.session import (
    RoutingAsyncSession,
    RoutingSyncSession,
    _SyncEngineSelectorWrapper,
)


class RoutingBindAsyncUser(UUIDAuditBase):
    """Minimal model for async routing bind regression tests."""

    __tablename__ = "routing_bind_async_users"

    name: Mapped[str] = mapped_column(String(length=100))  # pyright: ignore[reportUninitializedInstanceVariable]


class RoutingBindUserAsyncRepository(SQLAlchemyAsyncRepository[RoutingBindAsyncUser]):
    """Async repository for ``RoutingBindAsyncUser``."""

    model_type = RoutingBindAsyncUser


@pytest.fixture()
async def async_routing_session() -> AsyncIterator[RoutingAsyncSession]:
    """Create an async routing session backed by in-memory SQLite engines."""
    pytest.importorskip("aiosqlite")
    maker = RoutingAsyncSessionMaker(
        RoutingConfig(
            primary_connection_string="sqlite+aiosqlite://",
            read_replicas=["sqlite+aiosqlite://"],
        )
    )
    session = maker()
    try:
        yield session
    finally:
        await session.close()
        await maker.close_all()


def test_routing_async_session_class_attribute_sync_session_class() -> None:
    """Test that sync_session_class is set to RoutingSyncSession."""
    assert RoutingAsyncSession.sync_session_class == RoutingSyncSession


def test_sync_replica_selector_wrapper_has_replicas() -> None:
    """Test _SyncReplicaSelectorWrapper.has_replicas()."""
    async_engines: list[AsyncEngine] = []
    for i in range(2):
        async_engine: AsyncEngine = MagicMock()
        setattr(async_engine, "sync_engine", MagicMock(name=f"sync_engine_{i}"))
        async_engines.append(async_engine)

    async_selector: RoundRobinSelector[AsyncEngine] = RoundRobinSelector(async_engines)
    wrapper = _SyncEngineSelectorWrapper(async_selector)

    assert wrapper.has_replicas() is True


def test_sync_replica_selector_wrapper_has_no_replicas() -> None:
    """Test _SyncReplicaSelectorWrapper.has_replicas() with empty selector."""
    async_selector: RoundRobinSelector[AsyncEngine] = RoundRobinSelector([])
    wrapper = _SyncEngineSelectorWrapper(async_selector)

    assert wrapper.has_replicas() is False


def test_sync_replica_selector_wrapper_next() -> None:
    """Test _SyncReplicaSelectorWrapper.next() returns sync engine."""
    async_engines: list[AsyncEngine] = []
    for i in range(2):
        async_engine: AsyncEngine = MagicMock()
        setattr(async_engine, "sync_engine", MagicMock(name=f"sync_engine_{i}"))
        async_engines.append(async_engine)

    async_selector: RoundRobinSelector[AsyncEngine] = RoundRobinSelector(async_engines)
    wrapper = _SyncEngineSelectorWrapper(async_selector)

    sync_engine = wrapper.next()

    assert sync_engine is async_engines[0].sync_engine


def test_sync_replica_selector_wrapper_cycles_through_sync_engines() -> None:
    """Test _SyncReplicaSelectorWrapper cycles through sync engines."""
    async_engines: list[AsyncEngine] = []
    for i in range(2):
        async_engine: AsyncEngine = MagicMock()
        setattr(async_engine, "sync_engine", MagicMock(name=f"sync_engine_{i}"))
        async_engines.append(async_engine)

    async_selector: RoundRobinSelector[AsyncEngine] = RoundRobinSelector(async_engines)
    wrapper = _SyncEngineSelectorWrapper(async_selector)

    sync_engine_0 = wrapper.next()
    assert sync_engine_0 is async_engines[0].sync_engine

    sync_engine_1 = wrapper.next()
    assert sync_engine_1 is async_engines[1].sync_engine

    sync_engine_2 = wrapper.next()
    assert sync_engine_2 is async_engines[0].sync_engine


async def test_async_routing_session_exposes_none_bind(async_routing_session: RoutingAsyncSession) -> None:
    """A routing async session must expose ``bind`` as ``None``."""
    assert async_routing_session.bind is None


async def test_async_repository_constructs_with_routing_session(async_routing_session: RoutingAsyncSession) -> None:
    """Constructing an async repository on a routing session must resolve dialect via ``get_bind()``."""
    repo = RoutingBindUserAsyncRepository(session=async_routing_session)

    assert repo.session is async_routing_session
    assert repo._dialect.name == "sqlite"
    assert repo._dialect is async_routing_session.get_bind().dialect


async def test_query_repository_bind_group_async(tmp_path: Path) -> None:
    """Async QueryRepository routes all methods via bind_group."""
    import sqlite3
    from contextlib import closing

    from sqlalchemy import Integer, select
    from sqlalchemy.orm import DeclarativeBase

    from advanced_alchemy.repository import SQLAlchemyAsyncQueryRepository
    from advanced_alchemy.routing.context import reset_routing_context

    pytest.importorskip("aiosqlite")

    class _Base(DeclarativeBase):
        pass

    class _RouteItem(_Base):
        __tablename__ = "async_route_items"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(100))

    reset_routing_context()
    paths = {group: tmp_path / f"{group}.db" for group in ("default", "writer_b", "read")}
    for path in paths.values():
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE async_route_items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    with closing(sqlite3.connect(paths["writer_b"])) as db:
        db.execute("INSERT INTO async_route_items (id, name) VALUES (1, 'async-b'), (2, 'async-b2')")
        db.commit()

    config = RoutingConfig(engines={group: [f"sqlite+aiosqlite:///{path}"] for group, path in paths.items()})
    maker = RoutingAsyncSessionMaker(config)
    session = maker()
    try:
        qrepo = SQLAlchemyAsyncQueryRepository(session=session)
        assert await qrepo.count(select(_RouteItem), bind_group="writer_b") == 2
        assert (
            await qrepo.get_one(select(_RouteItem).where(_RouteItem.id == 1), bind_group="writer_b")
        ).name == "async-b"
        items, total = await qrepo.get_many_and_count(
            select(_RouteItem).limit(1).offset(10), count_with_window_function=True, bind_group="writer_b"
        )
        assert items == []
        assert total == 2
    finally:
        await session.close()
        await maker.close_all()
        reset_routing_context()


async def test_routing_async_populate_existing_and_refresh_writer_isolation(tmp_path: Path) -> None:
    """RoutingAsyncSession updates writer tracking on populate_existing/full refresh and preserves it on partial refresh."""
    import sqlite3
    from contextlib import closing

    from sqlalchemy import Integer, select
    from sqlalchemy.orm import DeclarativeBase, deferred

    from advanced_alchemy.exceptions import RepositoryError
    from advanced_alchemy.routing.context import reset_routing_context, use_bind_group

    pytest.importorskip("aiosqlite")

    class _Base(DeclarativeBase):
        pass

    class _AsyncRow(_Base):
        __tablename__ = "async_refresh_rows"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        name: Mapped[str] = mapped_column(String(100))
        bio: Mapped[str] = deferred(mapped_column(String(100)))

    reset_routing_context()
    paths = {group: tmp_path / f"{group}_refresh.db" for group in ("default", "writer_b", "read")}
    for group, path in paths.items():
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                "CREATE TABLE async_refresh_rows (id INTEGER PRIMARY KEY, name TEXT NOT NULL, bio TEXT NOT NULL)"
            )
            db.execute(
                "INSERT INTO async_refresh_rows (id, name, bio) VALUES (1, ?, ?)", (f"from_{group}", f"bio_{group}")
            )
            db.commit()

    config = RoutingConfig(
        sticky_after_write=False,
        engines={group: [f"sqlite+aiosqlite:///{path}"] for group, path in paths.items()},
    )
    maker = RoutingAsyncSessionMaker(config, session_config={"autoflush": False})
    session = maker()
    try:
        # 1. Load from default, then refresh via populate_existing=True from writer_b
        row = (await session.execute(select(_AsyncRow), execution_options={"bind_group": "default"})).scalar_one()
        assert row.name == "from_default"

        refreshed = (
            await session.execute(
                select(_AsyncRow).execution_options(populate_existing=True),
                execution_options={"bind_group": "writer_b"},
            )
        ).scalar_one()
        assert refreshed is row
        assert refreshed.name == "from_writer_b"

        # 2. Partial async refresh outside use_bind_group("writer_b") preserves writer_b tracking
        refreshed.name = "updated_async_writer_b"
        await session.refresh(refreshed, ["bio"])
        with pytest.raises(RepositoryError, match="Cannot switch writer group"):
            await session.flush()
        with use_bind_group("writer_b"):
            await session.commit()

        # 3. Full async refresh from default clears stale writer_b tracking
        with use_bind_group("default"):
            await session.refresh(row)
        assert row.name == "from_default"
        row.name = "updated_async_default"
        with pytest.raises(RepositoryError, match="Cannot switch writer group"), use_bind_group("writer_b"):
            await session.flush()
        await session.commit()
    finally:
        await session.close()
        await maker.close_all()
        reset_routing_context()

    with closing(sqlite3.connect(paths["default"])) as db:
        assert db.execute("SELECT name FROM async_refresh_rows WHERE id = 1").fetchone() == ("updated_async_default",)
    with closing(sqlite3.connect(paths["writer_b"])) as db:
        assert db.execute("SELECT name FROM async_refresh_rows WHERE id = 1").fetchone() == ("updated_async_writer_b",)

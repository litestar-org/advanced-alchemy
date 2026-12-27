"""Unit tests for cache-related listeners in advanced_alchemy._listeners."""

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from advanced_alchemy._listeners import (
    AsyncCacheListener,
    BaseCacheListener,
    CacheInvalidationListener,
    CacheInvalidationTracker,
    SyncCacheListener,
    get_cache_tracker,
    setup_cache_listeners,
)

# --- CacheInvalidationTracker Tests ---


def test_cache_invalidation_tracker_add_invalidation() -> None:
    mock_manager = MagicMock()
    tracker = CacheInvalidationTracker(mock_manager)
    tracker.add_invalidation("User", 1, "group1")

    assert ("User", 1, "group1") in tracker._pending_invalidations
    assert "User" in tracker._pending_model_bumps


def test_cache_invalidation_tracker_commit() -> None:
    mock_manager = MagicMock()
    tracker = CacheInvalidationTracker(mock_manager)
    tracker.add_invalidation("User", 1, "group1")

    tracker.commit()

    mock_manager.bump_model_version_sync.assert_called_with("User")
    mock_manager.invalidate_entity_sync.assert_called_with("User", 1, "group1")
    assert not tracker._pending_invalidations
    assert not tracker._pending_model_bumps


def test_cache_invalidation_tracker_rollback() -> None:
    mock_manager = MagicMock()
    tracker = CacheInvalidationTracker(mock_manager)
    tracker.add_invalidation("User", 1, "group1")

    tracker.rollback()

    mock_manager.bump_model_version_sync.assert_not_called()
    assert not tracker._pending_invalidations
    assert not tracker._pending_model_bumps


@pytest.mark.asyncio
async def test_cache_invalidation_tracker_commit_async() -> None:
    mock_manager = AsyncMock()
    tracker = CacheInvalidationTracker(mock_manager)
    tracker.add_invalidation("User", 1, "group1")

    await tracker.commit_async()

    mock_manager.bump_model_version_async.assert_called_with("User")
    mock_manager.invalidate_entity_async.assert_called_with("User", 1, "group1")
    assert not tracker._pending_invalidations
    assert not tracker._pending_model_bumps


# --- get_cache_tracker Tests ---


def test_get_cache_tracker_existing() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker}

    result = get_cache_tracker(session)
    assert result is tracker


def test_get_cache_tracker_create() -> None:
    session = MagicMock(spec=Session)
    session.info = {}
    mock_manager = MagicMock()

    result = get_cache_tracker(session, cache_manager=mock_manager, create=True)
    assert isinstance(result, CacheInvalidationTracker)
    assert session.info["_aa_cache_tracker"] is result


def test_get_cache_tracker_no_create() -> None:
    session = MagicMock(spec=Session)
    session.info = {}

    result = get_cache_tracker(session, create=False)
    assert result is None


# --- SyncCacheListener Tests ---


def test_sync_cache_listener_after_commit() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    SyncCacheListener.after_commit(session)

    tracker.commit.assert_called_once()
    assert "_aa_cache_tracker" not in session.info


def test_sync_cache_listener_after_rollback() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    SyncCacheListener.after_rollback(session)

    tracker.rollback.assert_called_once()
    assert "_aa_cache_tracker" not in session.info


def test_sync_cache_listener_disabled() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": False}

    SyncCacheListener.after_commit(session)

    tracker.commit.assert_not_called()


# --- AsyncCacheListener Tests ---


@pytest.mark.asyncio
async def test_async_cache_listener_after_commit() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    # Mock commit_async to verify it's scheduled
    tracker.commit_async = AsyncMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    AsyncCacheListener.after_commit(session)

    # Since it creates a task, we verify it popped the tracker
    assert "_aa_cache_tracker" not in session.info


def test_async_cache_listener_after_rollback() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    AsyncCacheListener.after_rollback(session)

    tracker.rollback.assert_called_once()
    assert "_aa_cache_tracker" not in session.info


# --- CacheInvalidationListener Tests ---


def test_cache_invalidation_listener_after_commit_sync_context() -> None:
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    try:
        CacheInvalidationListener.after_commit(session)
    except RuntimeError:
        # If no loop, it calls tracker.commit()
        pass


@pytest.mark.asyncio
async def test_cache_invalidation_listener_after_commit_async_context() -> None:
    from advanced_alchemy._listeners import _active_cache_operations

    session = MagicMock(spec=Session)
    tracker = MagicMock()
    tracker.commit_async = AsyncMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    CacheInvalidationListener.after_commit(session)

    # In async context (pytest-asyncio provides one), it should create a task
    assert len(_active_cache_operations) > 0
    task = next(iter(_active_cache_operations))
    await task
    assert "_aa_cache_tracker" not in session.info
    tracker.commit_async.assert_called_once()


# --- BaseCacheListener Tests ---


class TestBaseCacheListener(BaseCacheListener):
    pass


def test_base_cache_listener_is_listener_enabled() -> None:
    session = MagicMock(spec=Session)
    session.info = {}
    session.bind = None
    session.execution_options = None
    assert TestBaseCacheListener._is_listener_enabled(session) is True

    session.info = {"enable_cache_listener": False}
    assert TestBaseCacheListener._is_listener_enabled(session) is False


def test_base_cache_listener_execution_options() -> None:
    session = MagicMock(spec=Session)
    session.info = {}
    session.bind = None

    # Test execution_options via session
    session.execution_options = {"enable_cache_listener": False}
    assert TestBaseCacheListener._is_listener_enabled(session) is False

    session.execution_options = {"enable_cache_listener": True}
    assert TestBaseCacheListener._is_listener_enabled(session) is True


# --- Additional AsyncCacheListener Tests ---


def test_async_cache_listener_disabled() -> None:
    """AsyncCacheListener.after_commit returns early when listener is disabled."""
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": False}

    AsyncCacheListener.after_commit(session)

    # Tracker should not be touched
    tracker.commit.assert_not_called()
    # Tracker should still be in info (not popped)
    assert "_aa_cache_tracker" in session.info


def test_async_cache_listener_no_tracker_commit() -> None:
    """AsyncCacheListener.after_commit with no tracker is a no-op."""
    session = MagicMock(spec=Session)
    session.info = {"enable_cache_listener": True}
    session.bind = None
    session.execution_options = None

    AsyncCacheListener.after_commit(session)
    # No exception raised, no tracker to pop


def test_async_cache_listener_no_tracker_rollback() -> None:
    """AsyncCacheListener.after_rollback with no tracker is a no-op."""
    session = MagicMock(spec=Session)
    session.info = {"enable_cache_listener": True}

    AsyncCacheListener.after_rollback(session)
    # No exception raised


def test_sync_cache_listener_no_tracker_commit() -> None:
    """SyncCacheListener.after_commit with no tracker is a no-op."""
    session = MagicMock(spec=Session)
    session.info = {"enable_cache_listener": True}
    session.bind = None
    session.execution_options = None

    SyncCacheListener.after_commit(session)
    # No exception raised


def test_sync_cache_listener_no_tracker_rollback() -> None:
    """SyncCacheListener.after_rollback with no tracker is a no-op."""
    session = MagicMock(spec=Session)
    session.info = {"enable_cache_listener": True}

    SyncCacheListener.after_rollback(session)
    # No exception raised


# --- Additional CacheInvalidationListener Tests ---


def test_cache_invalidation_listener_sync_commit() -> None:
    """CacheInvalidationListener.after_commit calls tracker.commit() in sync context."""
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": True}

    # Ensure no running event loop (sync context)
    with patch("advanced_alchemy._listeners.asyncio.get_running_loop", side_effect=RuntimeError):
        CacheInvalidationListener.after_commit(session)

    tracker.commit.assert_called_once()
    assert "_aa_cache_tracker" not in session.info


def test_cache_invalidation_listener_rollback() -> None:
    """CacheInvalidationListener.after_rollback calls tracker.rollback()."""
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker}

    CacheInvalidationListener.after_rollback(session)

    tracker.rollback.assert_called_once()
    assert "_aa_cache_tracker" not in session.info


def test_cache_invalidation_listener_rollback_no_tracker() -> None:
    """CacheInvalidationListener.after_rollback with no tracker is a no-op."""
    session = MagicMock(spec=Session)
    session.info = {}

    CacheInvalidationListener.after_rollback(session)
    # No exception raised


def test_cache_invalidation_listener_disabled() -> None:
    """CacheInvalidationListener.after_commit returns early when disabled."""
    session = MagicMock(spec=Session)
    tracker = MagicMock()
    session.info = {"_aa_cache_tracker": tracker, "enable_cache_listener": False}

    CacheInvalidationListener.after_commit(session)

    tracker.commit.assert_not_called()


# --- Additional get_cache_tracker Tests ---


def test_get_cache_tracker_create_no_manager_returns_none() -> None:
    """get_cache_tracker with create=True but no cache_manager returns None."""
    session = MagicMock(spec=Session)
    session.info = {}

    result = get_cache_tracker(session, cache_manager=None, create=True)
    assert result is None


# --- Setup Tests ---


def test_setup_cache_listeners() -> None:
    with (
        patch("advanced_alchemy._listeners.event.listen") as mock_listen,
        patch("sqlalchemy.event.contains", return_value=False),
    ):
        setup_cache_listeners()
        assert mock_listen.called


def test_listener_enabled_honors_routing_default_engine_options() -> None:
    """_is_listener_enabled() honors execution_options on RoutingSyncSession's default engine."""
    from sqlalchemy import create_engine

    from advanced_alchemy._listeners import _is_listener_enabled  # pyright: ignore[reportPrivateUsage]
    from advanced_alchemy.config import RoutingConfig
    from advanced_alchemy.routing.selectors import EngineSelector, RoundRobinSelector
    from advanced_alchemy.routing.session import RoutingSyncSession

    disabled_engine = create_engine(
        "sqlite:///:memory:",
        execution_options={"enable_file_object_listener": False, "enable_cache_listener": False},
    )
    config = RoutingConfig(default_group="default", engines={"default": ["sqlite:///:memory:"]})
    selectors: dict[str, EngineSelector[Any]] = {"default": RoundRobinSelector([disabled_engine])}
    try:
        with RoutingSyncSession(
            routing_config=config,
            selectors=selectors,
            default_engine=disabled_engine,
        ) as session:
            assert session.bind is None
            assert _is_listener_enabled(session, "enable_file_object_listener") is False
            assert _is_listener_enabled(session, "enable_cache_listener") is False
    finally:
        disabled_engine.dispose()


def test_routing_ambient_bind_group_passed_to_cache_invalidation(tmp_path: Path) -> None:
    """update_many and upsert invalidate cache under ambient use_bind_group() effective_bind_group."""
    import sqlite3
    from contextlib import closing

    from sqlalchemy import Integer, String
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

    from advanced_alchemy.cache.config import CacheConfig
    from advanced_alchemy.cache.manager import CacheManager
    from advanced_alchemy.config import RoutingConfig
    from advanced_alchemy.repository import SQLAlchemySyncRepository
    from advanced_alchemy.routing import RoutingSyncSessionMaker, use_bind_group
    from advanced_alchemy.routing.context import reset_routing_context

    class _Base(DeclarativeBase):
        pass

    class _Item(_Base):
        __tablename__ = "route_cache_invalidation_items"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(100))

    class _ItemRepo(SQLAlchemySyncRepository[_Item]):
        model_type = _Item

    reset_routing_context()
    paths = {group: tmp_path / f"{group}.db" for group in ("default", "writer_b", "read")}
    for path in paths.values():
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE route_cache_invalidation_items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    config = RoutingConfig(engines={group: [f"sqlite:///{path}"] for group, path in paths.items()})
    maker = RoutingSyncSessionMaker(config)
    cache_mgr = CacheManager(CacheConfig())
    session = maker()
    try:
        repo = _ItemRepo(session=session, cache_manager=cache_mgr)
        repo.add(_Item(id=1, name="v1"), bind_group="writer_b", auto_commit=True)

        queued: list[tuple[Any, Any]] = []
        orig_queue = repo._queue_cache_invalidation  # pyright: ignore[reportPrivateUsage]

        def spy_queue(entity_id: Any, bind_group: Any = None) -> None:
            queued.append((entity_id, bind_group))
            orig_queue(entity_id, bind_group)

        with patch.object(repo, "_queue_cache_invalidation", side_effect=spy_queue), use_bind_group("writer_b"):
            repo.upsert(_Item(id=1, name="v2"), match_fields=["id"], auto_commit=True)
            repo.update_many([_Item(id=1, name="v3")], auto_commit=True)

        assert queued == [(1, "writer_b"), (1, "writer_b")]
    finally:
        session.close()
        maker.close_all()
        reset_routing_context()

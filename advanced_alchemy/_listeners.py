# ruff: noqa: BLE001, C901, PLR0915
"""Application ORM configuration."""

import asyncio
import datetime as dt
import logging
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional, Union, cast
from weakref import WeakKeyDictionary

from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.util.concurrency import await_only, in_greenlet

from advanced_alchemy.base import _get_instance_state  # pyright: ignore[reportPrivateUsage]
from advanced_alchemy.types.file_object import (
    FileObject,
    FileObjectSessionTracker,
    StorageRegistry,
    StoredObject,
)
from advanced_alchemy.types.mutables import MutableList
from advanced_alchemy.utils.deprecation import warn_deprecation
from advanced_alchemy.utils.sync_tools import is_async_context as _is_async_context_util

if TYPE_CHECKING:
    from collections.abc import Collection

    from sqlalchemy.ext.asyncio import async_scoped_session
    from sqlalchemy.orm import UOWTransaction, scoped_session
    from sqlalchemy.orm.state import InstanceState

    from advanced_alchemy.cache import CacheManager

_active_file_operations: set[asyncio.Task[Any]] = set()
"""Stores active file operations to prevent them from being garbage collected."""
_MAPPER_STORED_OBJECT_ATTRS_CACHE: "WeakKeyDictionary[Any, tuple[tuple[str, bool], ...]]" = WeakKeyDictionary()
_MAPPER_COLUMN_METADATA_CACHE: "WeakKeyDictionary[Any, tuple[frozenset[str], bool]]" = WeakKeyDictionary()
_MAPPER_CACHE_LOCK = threading.Lock()
_active_cache_operations: set[asyncio.Task[Any]] = set()
"""Stores active cache invalidation operations to prevent them from being garbage collected."""

_FILE_TRACKER_KEY = "_aa_file_tracker"
_CACHE_TRACKER_KEY = "_aa_cache_tracker"
_PENDING_ASYNC_TASKS_KEY = "_aa_pending_async_tasks"
_TOUCH_SKIP_KEYS: frozenset[str] = frozenset({"updated_at"})

logger = logging.getLogger("advanced_alchemy")


async def flush_pending_async_listener_tasks(session: Any) -> None:
    """Await any pending background async listener tasks attached to ``session``."""
    raw_info = getattr(session, "info", None)
    if not isinstance(raw_info, dict):
        return
    session_info = cast("dict[str, Any]", raw_info)
    while True:
        raw_pending = session_info.get(_PENDING_ASYNC_TASKS_KEY)
        if not isinstance(raw_pending, set) or not raw_pending:
            break
        pending = cast("set[asyncio.Task[Any]]", raw_pending)
        tasks: list[asyncio.Task[Any]] = list(pending)
        pending.difference_update(tasks)
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.warning("Async listener task failed after commit: %r", result)


def flush_pending_sync_listener_tasks(session: Any) -> None:
    """No-op counterpart for synchronous repository commits."""
    _ = session


def get_file_tracker(
    session: Session,
    create: bool = True,
) -> Optional[FileObjectSessionTracker]:
    """Get or create a file session tracker for the session.

    The tracker is stored on session.info to ensure proper scoping
    per session instance and avoid ContextVar collisions.

    Args:
        session: The SQLAlchemy session instance.
        create: Whether to create a new tracker if one doesn't exist.

    Returns:
        The file tracker or None if not available.
    """
    tracker: Optional[FileObjectSessionTracker] = session.info.get(_FILE_TRACKER_KEY)
    if tracker is None and create:
        raise_on_error = session.info.get("file_object_raise_on_error", True)
        tracker = FileObjectSessionTracker(raise_on_error=raise_on_error)
        session.info[_FILE_TRACKER_KEY] = tracker
    return tracker


def set_async_context(is_async: bool = True) -> None:  # noqa: ARG001
    """Set the async context flag.

    .. deprecated:: 1.9.0
        This function is no longer needed as listeners are now explicitly sync or async.
    """
    warn_deprecation(
        version="1.9.0",
        deprecated_name="set_async_context",
        kind="function",
        removal_in="2.0.0",
        info="Listeners are now explicitly sync or async, so this context flag is no longer needed.",
    )


def reset_async_context(token: Any) -> None:  # noqa: ARG001
    """Reset the async context flag using the provided token.

    .. deprecated:: 1.9.0
        This function is no longer needed as listeners are now explicitly sync or async.
    """
    warn_deprecation(
        version="1.9.0",
        deprecated_name="reset_async_context",
        kind="function",
        removal_in="2.0.0",
        info="Listeners are now explicitly sync or async, so this context flag is no longer needed.",
    )


def is_async_context() -> bool:
    """Check if we're in an async context.

    .. deprecated:: 1.9.0
        This function is no longer needed as listeners are now explicitly sync or async.
    """
    warn_deprecation(
        version="1.9.0",
        deprecated_name="is_async_context",
        kind="function",
        removal_in="2.0.0",
        alternative="advanced_alchemy.utils.sync_tools.is_async_context",
        info="This function in `_listeners` is deprecated. Use the utility in `sync_tools` or relying on explicit listener classes.",
    )
    return _is_async_context_util()


class FileObjectInspector:
    """Utilities for inspecting FileObject attribute changes."""

    @staticmethod
    def inspect_instance(instance: Any, tracker: FileObjectSessionTracker) -> None:
        """Inspect an instance for changes in FileObject attributes."""
        state = _get_instance_state(instance)
        if not state:
            return
        mapper = state.mapper
        if not mapper:
            return
        stored_attrs = _mapper_stored_object_attrs(mapper)
        if not stored_attrs:
            return
        _inspect_stored_object_attrs(instance, state, stored_attrs, tracker)

    @staticmethod
    def handle_single_attribute(attr_state: Any, tracker: FileObjectSessionTracker) -> None:
        """Handle inspection of a single FileObject attribute."""
        history = attr_state.history
        current_value: Optional[FileObject] = history.added[0] if history.added else None
        original_value: Optional[FileObject] = history.deleted[0] if history.deleted else None

        if current_value:
            pending_content = getattr(current_value, "_pending_source_content", None)
            pending_source_path = getattr(current_value, "_pending_source_path", None)
            if pending_content is not None:
                tracker.add_pending_save(current_value, pending_content)
            elif pending_source_path is not None:
                tracker.add_pending_save(current_value, pending_source_path)

        if original_value and original_value.path:
            tracker.add_pending_delete(original_value)

    @staticmethod
    def handle_multiple_attribute(
        instance: Any,
        attr_name: str,
        attr_state: Any,
        tracker: FileObjectSessionTracker,
    ) -> None:
        """Handle inspection of multiple FileObject attributes (MutableList)."""
        history = attr_state.history
        items_to_delete: set[FileObject] = set()
        items_to_save: dict[FileObject, Any] = {}

        current_list_instance: Optional[MutableList[FileObject]] = instance.__dict__.get(attr_name)
        original_list_from_history: Optional[MutableList[FileObject]] = history.deleted[0] if history.deleted else None
        current_list_from_history: Optional[MutableList[FileObject]] = history.added[0] if history.added else None

        if isinstance(current_list_instance, MutableList):
            removed_items_internal: set[FileObject] = getattr(
                current_list_instance,
                "_pending_removed",
                set[FileObject](),
            )
            valid_removed_internal = {item for item in removed_items_internal if item and item.path}
            if valid_removed_internal:
                logger.debug(
                    "[Multiple-Mutation] Found %d valid items in internal _pending_removed set.",
                    len(valid_removed_internal),
                )
                items_to_delete.update(valid_removed_internal)

        if original_list_from_history:
            logger.debug("[Multiple-Replacement] Processing list replacement via history.")
            original_items_set = {item for item in original_list_from_history if item.path}
            current_items_set = (
                {item for item in current_list_from_history if item.path}
                if current_list_from_history
                else set[FileObject]()
            )
            removed_due_to_replacement = original_items_set - current_items_set
            if removed_due_to_replacement:
                logger.debug(
                    "[Multiple-Replacement] Found %d items removed via replacement.",
                    len(removed_due_to_replacement),
                )
                items_to_delete.update(removed_due_to_replacement)

        if isinstance(current_list_instance, MutableList):
            pending_append = getattr(current_list_instance, "_pending_append", [])
            if pending_append:
                logger.debug("[Multiple-Mutation] Found %d items in _pending_append list.", len(pending_append))
                for item in pending_append:
                    pending_content = getattr(item, "_pending_source_content", None)
                    pending_source_path = getattr(item, "_pending_source_path", None)
                    if pending_content is not None:
                        items_to_save[item] = pending_content
                    elif pending_source_path is not None:
                        items_to_save[item] = pending_source_path

        if current_list_from_history:
            log_prefix = "[Multiple-New]" if not original_list_from_history else "[Multiple-Replacement]"
            logger.debug(
                "%s Checking current list from history (%d items) for pending saves.",
                log_prefix,
                len(current_list_from_history),
            )
            for item in current_list_from_history:
                pending_content = getattr(item, "_pending_source_content", None)
                pending_source_path = getattr(item, "_pending_source_path", None)
                if pending_content is not None and item not in items_to_save:
                    logger.debug("%s Found pending content for %r", log_prefix, item.filename)
                    items_to_save[item] = pending_content
                elif pending_source_path is not None and item not in items_to_save:
                    logger.debug("%s Found pending source path for %r", log_prefix, item.filename)
                    items_to_save[item] = pending_source_path

        if isinstance(current_list_instance, MutableList):
            finalize_method = getattr(current_list_instance, "_finalize_pending", None)
            if finalize_method:
                logger.debug("[Multiple] Calling _finalize_pending on list instance.")
                finalize_method()

        if items_to_delete:
            logger.debug("[Multiple] Scheduling %d items for deletion.", len(items_to_delete))
            for item_to_delete in items_to_delete:
                tracker.add_pending_delete(item_to_delete)

        if items_to_save:
            logger.debug("[Multiple] Scheduling %d items for saving.", len(items_to_save))
            for item_to_save, data in items_to_save.items():
                tracker.add_pending_save(item_to_save, data)

    @staticmethod
    def process_deleted_instance(
        instance: Any,
        mapper: Any,
        tracker: FileObjectSessionTracker,
    ) -> None:
        """Process an instance that is being deleted from the session."""
        for attr_name, is_multiple in _mapper_stored_object_attrs(mapper):
            original_value: Any = getattr(instance, attr_name, None)
            if original_value is None:
                continue

            if not is_multiple:
                tracker.add_pending_delete(original_value)
            elif isinstance(original_value, (list, MutableList)):
                for item in original_value:  # pyright: ignore
                    tracker.add_pending_delete(cast("FileObject", item))


_DEFAULT_INSPECT_INSTANCE = FileObjectInspector.inspect_instance


class BaseFileObjectListener:
    """Base class for FileObject event listeners."""

    @classmethod
    def before_flush(cls, session: Session, flush_context: "UOWTransaction", instances: Optional[object]) -> None:
        """Track FileObject changes before a flush."""
        new = session.new
        dirty = session.dirty
        deleted = session.deleted
        if not (new or dirty or deleted):
            return
        if not cls._is_listener_enabled(session):
            return

        tracker: Optional[FileObjectSessionTracker] = None
        use_fast_inspect = FileObjectInspector.inspect_instance is _DEFAULT_INSPECT_INSTANCE

        for collection in (new, dirty):
            for instance in collection:
                if use_fast_inspect:
                    state = _get_instance_state(instance)
                    if not state or not state.mapper:
                        continue
                    stored_attrs = _mapper_stored_object_attrs(state.mapper)
                    if not stored_attrs:
                        continue
                    if tracker is None:
                        tracker = get_file_tracker(session, create=True)
                        if not tracker:
                            return
                    _inspect_stored_object_attrs(instance, state, stored_attrs, tracker)
                else:
                    if tracker is None:
                        tracker = get_file_tracker(session, create=True)
                        if not tracker:
                            return
                    FileObjectInspector.inspect_instance(instance, tracker)

        for instance in deleted:
            state = _get_instance_state(instance)
            if not state:
                continue
            mapper = state.mapper
            if not mapper or not _mapper_stored_object_attrs(mapper):
                continue
            if tracker is None:
                tracker = get_file_tracker(session, create=True)
                if not tracker:
                    return
            FileObjectInspector.process_deleted_instance(instance, mapper, tracker)

    @classmethod
    def _is_listener_enabled(cls, session: Session) -> bool:
        return _is_listener_enabled(session, "enable_file_object_listener")


class SyncFileObjectListener(BaseFileObjectListener):
    """Synchronous FileObject listener."""

    @classmethod
    def after_commit(cls, session: Session) -> None:
        """Process file operations after a successful commit."""
        tracker = get_file_tracker(session, create=False)
        if tracker:
            tracker.commit()
            session.info.pop(_FILE_TRACKER_KEY, None)

    @classmethod
    def after_rollback(cls, session: Session) -> None:
        """Clean up pending file operations after a rollback."""
        tracker = get_file_tracker(session, create=False)
        if tracker:
            tracker.rollback()
            session.info.pop(_FILE_TRACKER_KEY, None)


class AsyncFileObjectListener(BaseFileObjectListener):
    """Asynchronous FileObject listener."""

    @classmethod
    def after_commit(cls, session: Session) -> None:
        """Process file operations after a successful commit."""
        tracker = get_file_tracker(session, create=False)
        if not tracker:
            return
        session.info.pop(_FILE_TRACKER_KEY, None)
        if not (getattr(tracker, "pending_saves", True) or getattr(tracker, "pending_deletes", True)):
            return

        async def _do_async_commit() -> None:
            try:
                await tracker.commit_async()
            except Exception as e:
                logger.debug("An error occurred while committing a file object: %s", e)

        t = asyncio.create_task(_do_async_commit())
        _active_file_operations.add(t)
        t.add_done_callback(_active_file_operations.discard)
        _register_session_async_task(session, t)
        if in_greenlet():
            await_only(t)

    @classmethod
    def after_rollback(cls, session: Session) -> None:
        """Clean up pending file operations after a rollback."""
        tracker = get_file_tracker(session, create=False)
        if not tracker:
            return
        session.info.pop(_FILE_TRACKER_KEY, None)
        if not (
            getattr(tracker, "pending_saves", True)
            or getattr(tracker, "pending_deletes", True)
            or getattr(tracker, "_saved_in_transaction", True)
        ):
            return

        async def _do_async_rollback() -> None:
            try:
                await tracker.rollback_async()
            except Exception as e:
                logger.debug("An error occurred during async FileObject rollback: %s", e)

        t = asyncio.create_task(_do_async_rollback())
        _active_file_operations.add(t)
        t.add_done_callback(_active_file_operations.discard)
        _register_session_async_task(session, t)
        if in_greenlet():
            await_only(t)


class FileObjectListener(SyncFileObjectListener, AsyncFileObjectListener):
    """Legacy FileObject listener that handles both sync and async via runtime checks.

    .. deprecated:: 1.9.0
        Use :class:`SyncFileObjectListener` or :class:`AsyncFileObjectListener` instead.
    """

    @classmethod
    def after_commit(cls, session: Session) -> None:
        if is_async_context():
            AsyncFileObjectListener.after_commit(session)
        else:
            SyncFileObjectListener.after_commit(session)

    @classmethod
    def after_rollback(cls, session: Session) -> None:
        if is_async_context():
            AsyncFileObjectListener.after_rollback(session)
        else:
            SyncFileObjectListener.after_rollback(session)


def setup_file_object_listeners(registry: Optional[StorageRegistry] = None) -> None:  # noqa: ARG001
    """Registers the FileObject event listeners globally.

    .. deprecated:: 1.9.0
        This function registers listeners globally on the Session class.
        Prefer using scoped listeners via SQLAlchemyConfig.
    """
    listeners = {
        "before_flush": FileObjectListener.before_flush,
        "after_commit": FileObjectListener.after_commit,
        "after_rollback": FileObjectListener.after_rollback,
    }

    for event_name, listener_func in listeners.items():
        if not event.contains(Session, event_name, listener_func):  # type: ignore[arg-type]
            event.listen(Session, event_name, listener_func)  # type: ignore[arg-type]

    async_listeners_to_register = {
        "after_commit": FileObjectListener.after_commit,
        "after_rollback": FileObjectListener.after_rollback,
    }
    for event_name, listener_func in async_listeners_to_register.items():
        if hasattr(AsyncSession, event_name) and not event.contains(AsyncSession, event_name, listener_func):
            event.listen(AsyncSession, event_name, listener_func)


class CacheInvalidationTracker:
    """Tracks pending cache invalidations for a session transaction.

    This tracker collects entity invalidations during a transaction and
    processes them only after a successful commit. On rollback, the
    pending invalidations are discarded.

    Note:
        Model version bumps are also deferred to commit to ensure rollbacks
        don't invalidate list caches when no DB change occurred.
    """

    __slots__ = ("_cache_manager", "_pending_invalidations", "_pending_model_bumps")

    def __init__(self, cache_manager: "CacheManager") -> None:
        self._cache_manager = cache_manager
        self._pending_invalidations: list[tuple[str, Any, Optional[str]]] = []
        self._pending_model_bumps: set[str] = set()

    def add_invalidation(self, model_name: str, entity_id: Any, bind_group: Optional[str] = None) -> None:
        """Queue an entity for cache invalidation.

        The actual invalidation and model version bump are deferred until
        commit() is called, ensuring rollbacks don't affect the cache.

        Args:
            model_name: The model/table name.
            entity_id: The entity's primary key value.
            bind_group: Optional routing group for multi-master configurations.
                When provided, only the cache entry for that bind_group is
                invalidated.
        """
        self._pending_invalidations.append((model_name, entity_id, bind_group))
        self._pending_model_bumps.add(model_name)

    def commit(self) -> None:
        """Process all pending invalidations after successful commit."""
        for model_name in self._pending_model_bumps:
            self._cache_manager.bump_model_version_sync(model_name)
        self._pending_model_bumps.clear()

        for model_name, entity_id, bind_group in self._pending_invalidations:
            self._cache_manager.invalidate_entity_sync(model_name, entity_id, bind_group)
        self._pending_invalidations.clear()

    def rollback(self) -> None:
        """Discard pending invalidations on rollback."""
        self._pending_invalidations.clear()
        self._pending_model_bumps.clear()

    async def commit_async(self) -> None:
        """Process all pending invalidations after successful commit (async-safe).

        This method performs cache I/O using the CacheManager async APIs so that
        dogpile backends (often sync network clients) never block the event loop.
        """
        for model_name in self._pending_model_bumps:
            await self._cache_manager.bump_model_version_async(model_name)
        self._pending_model_bumps.clear()

        for model_name, entity_id, bind_group in self._pending_invalidations:
            await self._cache_manager.invalidate_entity_async(model_name, entity_id, bind_group)
        self._pending_invalidations.clear()


def get_cache_tracker(
    session: "Union[Session, AsyncSession, scoped_session[Session], async_scoped_session[AsyncSession]]",
    cache_manager: Optional["CacheManager"] = None,
    create: bool = True,
) -> Optional[CacheInvalidationTracker]:
    """Get or create a cache invalidation tracker for the session.

    The tracker is stored on session.info to ensure proper scoping
    per session instance and avoid ContextVar collisions.

    Args:
        session: The SQLAlchemy session instance (sync or async, including scoped sessions).
        cache_manager: The CacheManager instance (required if create=True).
        create: Whether to create a new tracker if one doesn't exist.

    Returns:
        The cache tracker or None if not available.
    """
    tracker: Optional[CacheInvalidationTracker] = session.info.get(_CACHE_TRACKER_KEY)
    if tracker is None and create and cache_manager is not None:
        tracker = CacheInvalidationTracker(cache_manager)
        session.info[_CACHE_TRACKER_KEY] = tracker
    return tracker


class BaseCacheListener:
    """Base class for cache invalidation event listeners."""

    @classmethod
    def _is_listener_enabled(cls, session: Session) -> bool:
        """Check if cache listener is enabled for this session."""
        return _is_listener_enabled(session, "enable_cache_listener")


class SyncCacheListener(BaseCacheListener):
    """Synchronous cache invalidation listener."""

    @classmethod
    def after_commit(cls, session: Session) -> None:
        """Process cache invalidations after a successful commit."""
        tracker = get_cache_tracker(session, create=False)
        if not tracker:
            return
        if not cls._is_listener_enabled(session):
            return

        tracker.commit()
        session.info.pop(_CACHE_TRACKER_KEY, None)

    @classmethod
    def after_rollback(cls, session: Session) -> None:
        """Discard pending cache invalidations after a rollback."""
        tracker = get_cache_tracker(session, create=False)
        if tracker:
            tracker.rollback()
            session.info.pop(_CACHE_TRACKER_KEY, None)


class AsyncCacheListener(BaseCacheListener):
    """Asynchronous cache invalidation listener."""

    @classmethod
    def after_commit(cls, session: Session) -> None:
        """Process cache invalidations after a successful commit."""
        tracker = get_cache_tracker(session, create=False)
        if not tracker:
            return
        if not cls._is_listener_enabled(session):
            return

        task = asyncio.create_task(tracker.commit_async())
        _active_cache_operations.add(task)
        task.add_done_callback(_active_cache_operations.discard)
        _register_session_async_task(session, task)
        session.info.pop(_CACHE_TRACKER_KEY, None)

    @classmethod
    def after_rollback(cls, session: Session) -> None:
        """Discard pending cache invalidations after a rollback."""
        tracker = get_cache_tracker(session, create=False)
        if tracker:
            tracker.rollback()
            session.info.pop(_CACHE_TRACKER_KEY, None)


class CacheInvalidationListener(BaseCacheListener):
    """Unified cache invalidation listener for sync and async contexts.

    This class preserves the historical behavior of choosing sync vs async
    invalidation based on whether a running event loop is detected.
    """

    @classmethod
    def after_commit(cls, session: Session) -> None:
        """Process cache invalidations after a successful commit."""
        tracker = get_cache_tracker(session, create=False)
        if not tracker:
            return
        if not cls._is_listener_enabled(session):
            return

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            tracker.commit()
        else:
            task = asyncio.create_task(tracker.commit_async())
            _active_cache_operations.add(task)
            task.add_done_callback(_active_cache_operations.discard)
            _register_session_async_task(session, task)
        session.info.pop(_CACHE_TRACKER_KEY, None)

    @classmethod
    def after_rollback(cls, session: Session) -> None:
        """Discard pending cache invalidations after a rollback."""
        tracker = get_cache_tracker(session, create=False)
        if tracker:
            tracker.rollback()
            session.info.pop(_CACHE_TRACKER_KEY, None)


def setup_cache_listeners() -> None:
    """Register cache invalidation event listeners globally.

    This registers the unified listener on Session, which handles both sync
    and async contexts by detecting a running event loop at commit time.
    For more control, prefer using scoped listeners via SQLAlchemyConfig.
    """
    listeners = {
        "after_commit": CacheInvalidationListener.after_commit,
        "after_rollback": CacheInvalidationListener.after_rollback,
    }
    for event_name, listener_func in listeners.items():
        if not event.contains(Session, event_name, listener_func):
            event.listen(Session, event_name, listener_func)

    logger.debug("Cache invalidation listeners registered")


def touch_updated_timestamp(session: Session, *_: Any) -> None:
    """Set timestamp on update.

    Called from SQLAlchemy's
    :meth:`before_flush <sqlalchemy.orm.SessionEvents.before_flush>` event to bump the ``updated``
    timestamp on modified instances.

    Args:
        session: The sync :class:`Session <sqlalchemy.orm.Session>` instance that underlies the async
            session.
    """
    now: Optional[dt.datetime] = None
    for instance in session.dirty:
        state = _get_instance_state(instance)
        if not state or state.deleted:
            continue
        mapper = state.mapper
        committed = getattr(state, "committed_state", None)
        if isinstance(committed, dict):
            if not committed:
                continue
            _column_keys, has_updated_at = _mapper_column_metadata(mapper)
            if not has_updated_at:
                continue
            if "updated_at" in committed:
                updated_at_attr = state.attrs.get("updated_at")
                if not updated_at_attr or updated_at_attr.history.added:
                    continue
        else:
            if not hasattr(mapper.class_, "updated_at"):
                continue
            updated_at_attr = state.attrs.get("updated_at")
            if not updated_at_attr or updated_at_attr.history.added:
                continue

        if _has_persistent_column_changes(state, skip_keys=_TOUCH_SKIP_KEYS):
            if now is None:
                now = dt.datetime.now(dt.timezone.utc)
            instance.updated_at = now


def _register_session_async_task(session: Any, task: "asyncio.Task[Any]") -> None:
    """Register a background async listener task on ``session.info`` for synchronization."""
    raw_info = getattr(session, "info", None)
    if not isinstance(raw_info, dict):
        return
    session_info = cast("dict[str, Any]", raw_info)
    raw_pending = session_info.get(_PENDING_ASYNC_TASKS_KEY)
    if not isinstance(raw_pending, set):
        pending: set[asyncio.Task[Any]] = set()
        session_info[_PENDING_ASYNC_TASKS_KEY] = pending
    else:
        pending = cast("set[asyncio.Task[Any]]", raw_pending)
    pending.add(task)
    task.add_done_callback(pending.discard)


def _extract_execution_options(target: Any) -> "Optional[Mapping[str, Any]]":
    """Read execution options from a SQLAlchemy engine, connection, or session without cloning engines."""
    get_options = getattr(target, "get_execution_options", None)
    if callable(get_options):
        try:
            options = get_options()
        except Exception as e:
            logger.debug("Error calling get_execution_options on %r: %s", target, e)
        else:
            if isinstance(options, Mapping):
                return cast("Mapping[str, Any]", options)

    raw_options = getattr(target, "execution_options", None)
    if isinstance(raw_options, Mapping):
        return cast("Mapping[str, Any]", raw_options)

    private_options = getattr(target, "_execution_options", None)
    if isinstance(private_options, Mapping):
        return cast("Mapping[str, Any]", private_options)

    if callable(raw_options) and not isinstance(target, (Engine, Connection, AsyncEngine, AsyncConnection)):
        try:
            result = raw_options()
        except Exception as e:
            logger.debug("Error calling execution_options source: %s", e)
        else:
            if isinstance(result, Mapping):
                return cast("Mapping[str, Any]", result)

    return None


def _is_listener_enabled(session: Session, key: str) -> bool:
    """Check if a listener is enabled for this session.

    Checks session.info, engine execution_options (including sync_engine),
    and session execution_options, in that priority order.

    Args:
        session: The SQLAlchemy session instance.
        key: The key to check (e.g. ``"enable_file_object_listener"`` or ``"enable_cache_listener"``).

    Returns:
        Whether the listener is enabled.
    """
    session_info = getattr(session, "info", {})
    if key in session_info:
        return bool(session_info[key])

    targets: list[Any] = []
    bind: Any = session.bind
    if bind is None:
        default_engine = getattr(session, "_default_engine", None)
        if isinstance(default_engine, (Engine, Connection, AsyncEngine, AsyncConnection)):
            bind = default_engine
    if bind is not None:
        targets.append(bind)
        sync_engine = getattr(bind, "sync_engine", None)
        if sync_engine is not None:
            targets.append(sync_engine)
    targets.append(session)

    for target in targets:
        options = _extract_execution_options(target)
        if options is not None and key in options:
            return bool(options[key])

    return True


def _inspect_stored_object_attrs(
    instance: Any,
    state: "InstanceState[Any]",
    stored_attrs: "tuple[tuple[str, bool], ...]",
    tracker: FileObjectSessionTracker,
) -> None:
    for attr_name, is_multiple in stored_attrs:
        try:
            attr_state = state.attrs[attr_name]
        except KeyError:
            continue

        if not is_multiple:
            FileObjectInspector.handle_single_attribute(attr_state, tracker)
        else:
            FileObjectInspector.handle_multiple_attribute(instance, attr_name, attr_state, tracker)


def _mapper_stored_object_attrs(mapper: Any) -> "tuple[tuple[str, bool], ...]":
    """Return cached ``(attr_name, is_multiple)`` pairs on ``mapper`` backed by :class:`StoredObject`."""
    cached = _MAPPER_STORED_OBJECT_ATTRS_CACHE.get(mapper)
    if cached is not None:
        return cached
    with _MAPPER_CACHE_LOCK:
        cached = _MAPPER_STORED_OBJECT_ATTRS_CACHE.get(mapper)
        if cached is not None:
            return cached
        attrs = tuple(
            (attr_name, bool(getattr(attr.expression.type, "multiple", False)))
            for attr_name, attr in mapper.column_attrs.items()
            if isinstance(attr.expression.type, StoredObject)
        )
        _MAPPER_STORED_OBJECT_ATTRS_CACHE[mapper] = attrs
        return attrs


def _mapper_column_metadata(mapper: Any) -> "tuple[frozenset[str], bool]":
    """Return cached ``(column_attr_keys, has_updated_at)`` metadata for ``mapper``."""
    cached = _MAPPER_COLUMN_METADATA_CACHE.get(mapper)
    if cached is not None:
        return cached
    with _MAPPER_CACHE_LOCK:
        cached = _MAPPER_COLUMN_METADATA_CACHE.get(mapper)
        if cached is not None:
            return cached
        column_keys = frozenset(attr.key for attr in mapper.column_attrs)
        has_updated_at = "updated_at" in mapper.attrs
        metadata = (column_keys, has_updated_at)
        _MAPPER_COLUMN_METADATA_CACHE[mapper] = metadata
        return metadata


def _has_persistent_column_changes(
    state: "InstanceState[Any]",
    *,
    skip_keys: "Optional[Collection[str]]" = None,
) -> bool:
    """Check if any mapped column (excluding ``skip_keys``) has modifications pending flush."""
    if skip_keys is None:
        skip_keys = ()

    mapper = state.mapper
    committed = getattr(state, "committed_state", None)
    if isinstance(committed, dict):
        if not committed:
            return False
        committed_dict = cast("dict[str, Any]", committed)
        column_keys, _ = _mapper_column_metadata(mapper)
        for key in committed_dict:
            if key in skip_keys or key not in column_keys:
                continue
            attr_state = state.attrs.get(key)
            if attr_state is not None and attr_state.history.has_changes():
                return True
        return False

    for attr in mapper.column_attrs:
        if attr.key in skip_keys:
            continue
        attr_state = state.attrs.get(attr.key)
        if attr_state is not None and attr_state.history.has_changes():
            return True
    return False

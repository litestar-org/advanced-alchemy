"""Routing-aware session classes for read/write routing.

This module provides custom SQLAlchemy session classes that implement
read/write routing via the ``get_bind()`` method.
"""

import threading
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Optional, Union, cast
from weakref import WeakKeyDictionary

from sqlalchemy import Delete, Insert, Update, event, util
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio.scoping import async_scoped_session
from sqlalchemy.orm import Mapper, Session
from sqlalchemy.orm.attributes import instance_state
from sqlalchemy.orm.scoping import scoped_session

from advanced_alchemy.exceptions import RepositoryError
from advanced_alchemy.routing.context import (
    bind_group_var,
    force_primary_var,
    set_sticky_primary,
    stick_to_primary_var,
)

if TYPE_CHECKING:
    from sqlalchemy import Engine
    from sqlalchemy.ext.asyncio import AsyncEngine
    from sqlalchemy.orm.state import InstanceState

    from advanced_alchemy.config.routing import RoutingConfig
    from advanced_alchemy.routing.selectors import EngineSelector


__all__ = (
    "RoutingAsyncSession",
    "RoutingSyncSession",
    "record_routing_instance_group",
    "validate_routing_writer_group",
)

_ROUTING_INSTANCE_GROUPS_KEY = "_aa_routing_instance_groups"
_ROUTING_LOAD_LISTENER_LOCK = threading.Lock()
_routing_load_listener_registered = False


def _ensure_routing_load_listener() -> None:
    """Register the ORM ``load`` and ``refresh`` listeners lazily once a routing session is constructed."""
    global _routing_load_listener_registered  # noqa: PLW0603
    if _routing_load_listener_registered:
        return
    with _ROUTING_LOAD_LISTENER_LOCK:
        if not event.contains(Mapper, "load", _remember_loaded_writer):
            event.listen(Mapper, "load", _remember_loaded_writer)
        if not event.contains(Mapper, "refresh", _remember_refreshed_writer):
            event.listen(Mapper, "refresh", _remember_refreshed_writer)
        _routing_load_listener_registered = True


class RoutingSyncSession(Session):
    """Synchronous session with read/write routing via ``get_bind()``.

    This session class extends SQLAlchemy's :class:`Session` to provide
    automatic routing of operations to different engine groups (e.g. writer/reader).

    The routing decision is made in ``get_bind()`` based on:
    1. Execution options (``bind_group``)
    2. Context variables (``bind_group``, ``force_primary``)
    3. Stickiness state
    4. Operation type (Write vs Read)

    Attributes:
        _default_engine: The default (write) database engine.
        _selectors: Map of group names to engine selectors.
        _routing_config: Configuration for routing behavior.
    """

    _default_engine: "Engine"
    _selectors: "dict[str, EngineSelector[Engine]]"
    _routing_config: "RoutingConfig"
    _active_bind_group: Optional[str]

    def __init__(
        self,
        routing_config: "RoutingConfig",
        selectors: "dict[str, EngineSelector[Engine]]",
        default_engine: "Engine",
        **kwargs: Any,
    ) -> None:
        """Initialize the routing session.

        Args:
            routing_config: Configuration for routing behavior.
            selectors: Map of group names to engine selectors.
            default_engine: The default (fallback/write) engine.
            **kwargs: Additional arguments passed to the parent Session.
        """
        kwargs.pop("bind", None)
        kwargs.pop("binds", None)
        self.bind = None
        super().__init__(**kwargs)
        self._default_engine = default_engine
        self._selectors = selectors
        self._routing_config = routing_config
        self._active_bind_group = None
        _ensure_routing_load_listener()

    @property
    def routing_config(self) -> "RoutingConfig":
        """Return the configuration that selects the default writer and read group."""
        return self._routing_config

    @staticmethod
    def _extract_clause_bind_group(clause: Optional[Any]) -> Optional[str]:
        if clause is None:
            return None
        options: Any = None
        get_execution_options = getattr(clause, "get_execution_options", None)
        if callable(get_execution_options):
            try:
                options = get_execution_options()
            except (AttributeError, TypeError):
                options = None
        if not isinstance(options, Mapping):
            options = getattr(clause, "_execution_options", None)
        if isinstance(options, Mapping):
            bind_group = cast("Mapping[str, Any]", options).get("bind_group")
            if isinstance(bind_group, str) and bind_group:
                return bind_group
        return None

    def _prepare_bind_group_call(
        self,
        statement: Any,
        execution_options: Any,
        bind_arguments: Optional[dict[str, Any]],
    ) -> tuple[Optional[str], Optional[dict[str, Any]]]:
        explicit_group: Optional[str] = None
        if isinstance(bind_arguments, Mapping):
            raw_arg = bind_arguments.get("bind_group")
            if isinstance(raw_arg, str) and raw_arg:
                explicit_group = raw_arg
        if explicit_group is None and isinstance(execution_options, Mapping):
            raw = cast("Mapping[str, Any]", execution_options).get("bind_group")
            if isinstance(raw, str) and raw:
                explicit_group = raw
        if explicit_group is None:
            explicit_group = self._extract_clause_bind_group(statement)
        effective_group = explicit_group or self._active_bind_group or bind_group_var.get()
        if effective_group is not None and (bind_arguments is None or "bind_group" not in bind_arguments):
            merged_bind_args = dict(bind_arguments) if bind_arguments else {}
            merged_bind_args["bind_group"] = effective_group
            return explicit_group, merged_bind_args
        return explicit_group, bind_arguments

    def execute(
        self,
        statement: Any,
        params: Optional[Any] = None,
        *,
        execution_options: Any = util.EMPTY_DICT,
        bind_arguments: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        explicit_group, bind_arguments = self._prepare_bind_group_call(statement, execution_options, bind_arguments)
        previous_group = self._active_bind_group
        if explicit_group is not None:
            self._active_bind_group = explicit_group
        try:
            return super().execute(
                statement,
                params=params,
                execution_options=execution_options,
                bind_arguments=bind_arguments,
                **kwargs,
            )
        finally:
            self._active_bind_group = previous_group

    def scalars(
        self,
        statement: Any,
        params: Optional[Any] = None,
        *,
        execution_options: Any = util.EMPTY_DICT,
        bind_arguments: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        explicit_group, bind_arguments = self._prepare_bind_group_call(statement, execution_options, bind_arguments)
        previous_group = self._active_bind_group
        if explicit_group is not None:
            self._active_bind_group = explicit_group
        try:
            return super().scalars(
                statement,
                params=params,
                execution_options=execution_options,
                bind_arguments=bind_arguments,
                **kwargs,
            )
        finally:
            self._active_bind_group = previous_group

    def scalar(
        self,
        statement: Any,
        params: Optional[Any] = None,
        *,
        execution_options: Any = util.EMPTY_DICT,
        bind_arguments: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        explicit_group, bind_arguments = self._prepare_bind_group_call(statement, execution_options, bind_arguments)
        previous_group = self._active_bind_group
        if explicit_group is not None:
            self._active_bind_group = explicit_group
        try:
            return super().scalar(
                statement,
                params=params,
                execution_options=execution_options,
                bind_arguments=bind_arguments,
                **kwargs,
            )
        finally:
            self._active_bind_group = previous_group

    def get_bind(
        self,
        mapper: Optional[Union["Mapper[Any]", type[Any]]] = None,
        clause: Optional[Any] = None,
        **kwargs: Any,
    ) -> "Engine":
        """Route to appropriate engine based on operation and context.

        Args:
            mapper: Optional mapper for the operation.
            clause: The SQL clause being executed.
            **kwargs: Additional keyword arguments.

        Returns:
            The selected engine.
        """
        explicit_bind_group = kwargs.get("bind_group")
        if isinstance(explicit_bind_group, str) and explicit_bind_group:
            return self._get_engine_for_group(explicit_bind_group)

        clause_bind_group = self._extract_clause_bind_group(clause)
        if clause_bind_group is not None:
            return self._get_engine_for_group(clause_bind_group)

        if self._active_bind_group:
            return self._get_engine_for_group(self._active_bind_group)

        bind_group = bind_group_var.get()
        if bind_group:
            return self._get_engine_for_group(bind_group)

        if self._should_use_default_group(clause):
            return self._get_engine_for_group(self._routing_config.default_group)

        return self._get_engine_for_group(self._routing_config.read_group)

    def _get_engine_for_group(self, group: str) -> "Engine":
        """Get an engine for the specified group.

        Args:
            group: Name of the engine group.

        Returns:
            An engine from the group, or the default engine if group not found.
        """
        if group in self._selectors:
            selector = self._selectors[group]
            if selector.has_engines():
                return selector.next()

        return self._default_engine

    def _should_use_default_group(self, clause: Optional[Any]) -> bool:
        """Determine if the operation should use the default (writer) group.

        Args:
            clause: The SQL clause being executed.

        Returns:
            ``True`` if default group should be used.
        """
        if not self._routing_config.enabled:
            return True

        if force_primary_var.get():
            return True

        if stick_to_primary_var.get():
            return True

        if self._flushing:
            if self._routing_config.sticky_after_write:
                set_sticky_primary()
            return True

        if clause is not None and (
            isinstance(clause, (Insert, Update, Delete)) or getattr(clause, "is_dml", False) is True
        ):
            if self._routing_config.sticky_after_write:
                set_sticky_primary()
            return True

        return self._has_for_update(clause)

    def _has_for_update(self, clause: Optional[Any]) -> bool:
        """Check if the clause has FOR UPDATE.

        Args:
            clause: The SQL clause to check.

        Returns:
            ``True`` if FOR UPDATE is present.
        """
        if clause is None:
            return False
        for_update_arg = getattr(clause, "_for_update_arg", None)
        return for_update_arg is not None

    def _prune_non_persistent_groups(self) -> None:
        groups: Optional[WeakKeyDictionary[InstanceState[Any], str]] = self.info.get(_ROUTING_INSTANCE_GROUPS_KEY)
        if not groups:
            return
        for state in [state for state in list(groups) if not state.persistent]:
            groups.pop(state, None)

    def commit(self) -> None:
        """Commit the transaction and reset sticky-to-primary state."""
        super().commit()
        self._prune_non_persistent_groups()
        if self._routing_config.reset_stickiness_on_commit:
            stick_to_primary_var.set(False)

    def rollback(self) -> None:
        """Rollback the transaction, prune evicted transient tracking, and reset stickiness."""
        super().rollback()
        self._prune_non_persistent_groups()
        stick_to_primary_var.set(False)


def _get_routing_sync_session(session: Any) -> Optional[RoutingSyncSession]:
    """Return the underlying ``RoutingSyncSession`` when ``session`` is a routing session."""
    if isinstance(session, RoutingSyncSession):
        return session
    resolved: Any = cast("Any", session)() if isinstance(session, (scoped_session, async_scoped_session)) else session
    sync_session = getattr(resolved, "sync_session", resolved)
    return sync_session if isinstance(sync_session, RoutingSyncSession) else None


def record_routing_instance_group(
    session: Any,
    instances: Iterable[Any],
    group: Optional[str],
) -> None:
    """Associate ``instances`` with ``group`` on a routing session for writer-switch validation."""
    routing_session = _get_routing_sync_session(session)
    if routing_session is None:
        return
    default_group = routing_session.routing_config.default_group
    if not group or group == default_group:
        groups: Optional[WeakKeyDictionary[InstanceState[Any], str]] = routing_session.info.get(
            _ROUTING_INSTANCE_GROUPS_KEY
        )
        if groups:
            for instance in instances:
                groups.pop(instance_state(instance), None)
        return
    groups = routing_session.info.get(_ROUTING_INSTANCE_GROUPS_KEY)
    if groups is None:
        groups = WeakKeyDictionary()
        routing_session.info[_ROUTING_INSTANCE_GROUPS_KEY] = groups
    for instance in instances:
        groups[instance_state(instance)] = group


def validate_routing_writer_group(session: Any, bind_group: Optional[str] = None) -> Optional[str]:
    """Reject a group switch before a session-wide flush can move pending writes."""
    routing_session = _get_routing_sync_session(session)
    if routing_session is None:
        return bind_group or bind_group_var.get()
    target = bind_group or routing_session._active_bind_group or bind_group_var.get()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    if routing_session._is_clean():  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        return target
    default = routing_session.routing_config.default_group
    target_group = target or default
    groups: Optional[WeakKeyDictionary[InstanceState[Any], str]] = routing_session.info.get(
        _ROUTING_INSTANCE_GROUPS_KEY
    )
    if not groups and target_group == default:
        return target
    for pending in (routing_session.new, routing_session.dirty, routing_session.deleted):
        for instance in pending:
            source = groups.get(instance_state(instance), default) if groups else default
            if source != target_group:
                msg = f"Cannot switch writer group from {source!r} to {target_group!r} with pending changes."
                raise RepositoryError(msg)
    return target


@event.listens_for(RoutingSyncSession, "after_attach")
def _remember_attached_writer(session: RoutingSyncSession, instance: Any) -> None:
    """Keep objects staged directly in a bind context on the same writer as repository changes."""
    group = session._active_bind_group or bind_group_var.get()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    record_routing_instance_group(session, (instance,), group)


def _remember_loaded_writer(target: Any, context: Any) -> None:
    """Track non-read-replica bind groups on instances loaded into a routing session.

    Uses the ORM ``load`` event's :class:`~sqlalchemy.orm.context.QueryContext` so lazy
    result iteration after ``execute()`` returns still records the originating bind group.
    """
    session = getattr(context, "session", None)
    if not isinstance(session, RoutingSyncSession):
        return
    group: Optional[str] = None
    bind_arguments = getattr(context, "bind_arguments", None)
    if isinstance(bind_arguments, Mapping):
        raw_bind_arg = cast("Mapping[str, Any]", bind_arguments).get("bind_group")
        if isinstance(raw_bind_arg, str) and raw_bind_arg:
            group = raw_bind_arg
    if group is None:
        execution_options = getattr(context, "execution_options", None)
        if isinstance(execution_options, Mapping):
            raw_exec_opt = cast("Mapping[str, Any]", execution_options).get("bind_group")
            if isinstance(raw_exec_opt, str) and raw_exec_opt:
                group = raw_exec_opt
    if group is None:
        group = RoutingSyncSession._extract_clause_bind_group(getattr(context, "query", None))  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    if group is None:
        group = session._active_bind_group or bind_group_var.get()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    if group and group != session.routing_config.read_group:
        record_routing_instance_group(session, (target,), group)
    else:
        record_routing_instance_group(session, (target,), None)


def _remember_refreshed_writer(target: Any, context: Any, attrs: Any) -> None:
    """Update tracked writer groups on full refreshes and ``populate_existing=True`` queries.

    Ignores partial attribute loads (such as deferred or expired column lazy loads and
    partial ``session.refresh(obj, ['col'])`` calls) so existing writer-group tracking
    and pending dirty writes on other columns are never silently clobbered.
    """
    if attrs is not None and not getattr(context, "populate_existing", False):
        return
    _remember_loaded_writer(target, context)


@event.listens_for(RoutingSyncSession, "before_flush")
def _validate_routing_before_flush(session: RoutingSyncSession, flush_context: Any, instances: Any) -> None:
    """Prevent autoflush or direct flush/commit from flushing pending writes to a different writer group."""
    _ = (flush_context, instances)
    validate_routing_writer_group(session, session._active_bind_group)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]


class RoutingAsyncSession(AsyncSession):
    """Async session with read/write routing support.

    Wraps :class:`RoutingSyncSession` to provide async routing capabilities.
    """

    sync_session_class: "type[Session]" = RoutingSyncSession

    def __init__(
        self,
        routing_config: "RoutingConfig",
        selectors: "dict[str, EngineSelector[AsyncEngine]]",
        default_engine: "AsyncEngine",
        **kwargs: Any,
    ) -> None:
        """Initialize the async routing session.

        Exposes ``bind`` as ``None`` so callers (such as repositories) fall back to
        ``get_bind()`` for dialect resolution rather than raising ``AttributeError``.

        Args:
            routing_config: Configuration for routing behavior.
            selectors: Map of group names to async engine selectors.
            default_engine: The default (fallback/write) async engine.
            **kwargs: Additional arguments passed to the parent AsyncSession.
        """
        kwargs.pop("bind", None)
        kwargs.pop("binds", None)

        sync_selectors = {name: _SyncEngineSelectorWrapper(selector) for name, selector in selectors.items()}
        sync_session_class = kwargs.pop("sync_session_class", RoutingSyncSession)

        super().__init__(
            sync_session_class=sync_session_class,
            routing_config=routing_config,
            selectors=sync_selectors,
            default_engine=default_engine.sync_engine,
            **kwargs,
        )
        self.bind = cast("Any", None)
        self._default_engine = default_engine
        self._selectors = selectors
        self._routing_config = routing_config

    @property
    def primary_engine(self) -> "AsyncEngine":
        """Get the primary (default) async engine.

        Returns:
            The default database engine.
        """
        return self._default_engine

    @property
    def routing_config(self) -> "RoutingConfig":
        """Get the routing configuration.

        Returns:
            The routing configuration.
        """
        return self._routing_config


class _SyncEngineSelectorWrapper:
    """Wrapper to adapt async engine selector for sync session.

    This wrapper extracts sync engines from async engines in the selector.
    """

    __slots__ = ("_async_selector",)

    def __init__(self, async_selector: "EngineSelector[AsyncEngine]") -> None:
        """Initialize the wrapper.

        Args:
            async_selector: The async engine selector to wrap.
        """
        self._async_selector = async_selector

    def has_engines(self) -> bool:
        """Check if any engines are configured.

        Returns:
            ``True`` if at least one engine is available.
        """
        return self._async_selector.has_engines()

    def has_replicas(self) -> bool:
        """Check if any replicas are configured (alias for has_engines).

        Returns:
            ``True`` if at least one engine is available.
        """
        return self.has_engines()

    def next(self) -> "Engine":
        """Get the next engine's sync engine.

        Returns:
            The sync engine for the next selection.
        """
        return self._async_selector.next().sync_engine

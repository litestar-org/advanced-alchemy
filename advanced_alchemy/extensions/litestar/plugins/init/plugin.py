import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Union, cast

from anyio import CancelScope
from litestar.concurrency import sync_to_thread
from litestar.connection import ASGIConnection
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.dto import DTOData
from litestar.enums import ScopeType
from litestar.middleware import ASGIMiddleware
from litestar.plugins import CLIPlugin, InitPlugin
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_scoped_session
from sqlalchemy.orm import Session, scoped_session

from advanced_alchemy.exceptions import ImproperConfigurationError, RepositoryError
from advanced_alchemy.extensions.litestar._compat import (
    HAS_LITESTAR_PROVIDER,
    TypeDependency,
    build_cleanup_middleware_constraints,
    create_dependency_provider,
    create_type_alias_provider,
    resolve_app_scope,
    resolve_handler_scope,
)
from advanced_alchemy.extensions.litestar._utils import (
    get_aa_scope_namespace,
    get_closed_session_scope_key,
)
from advanced_alchemy.extensions.litestar.exception_handler import exception_to_http_response
from advanced_alchemy.extensions.litestar.plugins import _slots_base
from advanced_alchemy.extensions.litestar.plugins.init.config.asyncio import SQLAlchemyAsyncConfig
from advanced_alchemy.extensions.litestar.plugins.init.config.common import claim_unique_key
from advanced_alchemy.extensions.litestar.plugins.init.config.sync import SQLAlchemySyncConfig
from advanced_alchemy.filters import (
    BeforeAfterFilter,
    BooleanFilter,
    ChoicesFilter,
    ComparisonFilter,
    CursorFilter,
    CursorKey,
    ExistsFilter,
    FilterGroup,
    FilterMap,
    FilterSet,
    FilterTypes,
    InAnyFilter,
    InCollectionFilter,
    LimitOffsetFilter,
    LogicalOperatorMap,
    MultiFilter,
    NotExistsFilter,
    NotInCollectionFilter,
    NotInSearchFilter,
    NotNullFilter,
    NullFilter,
    OnBeforeAfterFilter,
    OrderByFilter,
    RelationshipFilter,
    SearchFilter,
    StatementFilter,
    StatementTypeT,
)
from advanced_alchemy.service import (
    CursorPagination,
    ModelDictListT,
    ModelDictT,
    ModelDTOT,
    ModelOrRowMappingT,
    ModelT,
    OffsetPagination,
    ServiceGroup,
)
from advanced_alchemy.utils.dependencies import (
    CursorDefaults,
    finalize_async_session,
    finalize_sync_session_async,
    resolve_cursor_defaults,
    resolve_manage_lifespan,
)

if TYPE_CHECKING:
    from click import Group
    from litestar.config.app import AppConfig
    from litestar.types import ASGIApp, BeforeMessageSendHookHandler, Receive, Scope, Send

__all__ = ("SQLAlchemyInitPlugin",)

logger = logging.getLogger("advanced_alchemy.extensions.litestar")
_CLEANUP_SCOPE_TYPES: frozenset[str] = frozenset({"http", "websocket"})


signature_namespace_values: dict[str, Any] = {
    "BeforeAfterFilter": BeforeAfterFilter,
    "BeforeAfter": BeforeAfterFilter,
    "OnBeforeAfterFilter": OnBeforeAfterFilter,
    "OnBeforeAfter": OnBeforeAfterFilter,
    "InCollectionFilter": InCollectionFilter,
    "CollectionFilter": InCollectionFilter,
    "LimitOffsetFilter": LimitOffsetFilter,
    "LimitOffset": LimitOffsetFilter,
    "OrderByFilter": OrderByFilter,
    "OrderBy": OrderByFilter,
    "SearchFilter": SearchFilter,
    "NotInCollectionFilter": NotInCollectionFilter,
    "NotInSearchFilter": NotInSearchFilter,
    "FilterTypes": FilterTypes,
    "OffsetPagination": OffsetPagination,
    "CursorFilter": CursorFilter,
    "CursorKey": CursorKey,
    "CursorPagination": CursorPagination,
    "ExistsFilter": ExistsFilter,
    "DTOData": DTOData,
    "NamedDependency": NamedDependency,
    "ModelT": ModelT,
    "ModelDictT": ModelDictT,
    "ModelDTOT": ModelDTOT,
    "ModelDictListT": ModelDictListT,
    "ModelOrRowMappingT": ModelOrRowMappingT,
    "Session": Session,
    "scoped_session": scoped_session,
    "AsyncSession": AsyncSession,
    "async_scoped_session": async_scoped_session,
    "FilterGroup": FilterGroup,
    "NotExistsFilter": NotExistsFilter,
    "MultiFilter": MultiFilter,
    "ComparisonFilter": ComparisonFilter,
    "StatementTypeT": StatementTypeT,
    "StatementFilter": StatementFilter,
    "LogicalOperatorMap": LogicalOperatorMap,
    "InAnyFilter": InAnyFilter,
    "FilterMap": FilterMap,
    "FilterSet": FilterSet,
    "ServiceGroup": ServiceGroup,
    "BooleanFilter": BooleanFilter,
    "ChoicesFilter": ChoicesFilter,
    "NullFilter": NullFilter,
    "NotNullFilter": NotNullFilter,
    "RelationshipFilter": RelationshipFilter,
}
if TypeDependency is not None:
    signature_namespace_values["TypeDependency"] = TypeDependency


def _build_session_provider_callable(
    config: "Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]",
) -> Callable[..., Any]:
    """Wrap ``config.provide_session`` to resolve ``scope`` via ``ASGIConnection``."""
    session_return_type: type[Any] = AsyncSession if isinstance(config, SQLAlchemyAsyncConfig) else Session

    def provide_session(state: State, connection: ASGIConnection[Any, Any, Any, Any]) -> Any:
        return config.provide_session(state=state, scope=connection.scope)

    provide_session.__annotations__ = {
        "state": State,
        "connection": ASGIConnection,
        "return": session_return_type,
    }
    return provide_session


class SQLAlchemyInitPlugin(InitPlugin, CLIPlugin, _slots_base.SlotsBase):
    """SQLAlchemy application lifecycle configuration."""

    def __init__(
        self,
        config: Union[
            "SQLAlchemyAsyncConfig",
            "SQLAlchemySyncConfig",
            "Sequence[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]",
        ],
    ) -> None:
        """Initialize ``SQLAlchemyPlugin``.

        Args:
            config: configure DB connection and hook handlers and dependencies.
        """
        self._config = config
        self._cursor_defaults = resolve_cursor_defaults(self.config)

    @property
    def config(self) -> "Sequence[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]":
        return self._config if isinstance(self._config, Sequence) else [self._config]

    @property
    def cursor_defaults(self) -> CursorDefaults:
        """Cursor token options the configurations set for the application's filter dependencies."""
        return self._cursor_defaults

    def on_cli_init(self, cli: "Group") -> None:
        from advanced_alchemy.extensions.litestar.cli import database_group
        from advanced_alchemy.utils.cli_tools import add_command_with_aliases

        add_command_with_aliases(cli, database_group)

    def _deduplicate_config_keys(self, app_config: "AppConfig") -> None:
        used_scope_keys: set[str] = set()
        used_engine_state_keys: set[str] = set()
        used_session_maker_keys: set[str] = set()
        for existing_plugin in app_config.plugins:
            if existing_plugin is self:
                break
            if isinstance(existing_plugin, SQLAlchemyInitPlugin):
                for existing_cfg in existing_plugin.config:
                    existing_manages_lifespan = resolve_manage_lifespan(
                        disable_di=existing_cfg.disable_di,
                        manage_lifespan=existing_cfg.manage_lifespan,
                    )
                    if not existing_cfg.disable_di:
                        used_scope_keys.add(existing_cfg.session_scope_key)
                    if not existing_cfg.disable_di or existing_manages_lifespan:
                        used_engine_state_keys.add(existing_cfg.engine_app_state_key)
                        used_session_maker_keys.add(existing_cfg.session_maker_app_state_key)

        for config in self.config:
            manages_lifespan = resolve_manage_lifespan(
                disable_di=config.disable_di,
                manage_lifespan=config.manage_lifespan,
            )
            if not config.disable_di:
                if config.session_scope_key in used_scope_keys:
                    if config._before_send_preset is None:  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                        raise ImproperConfigurationError(
                            detail="When using multiple configurations, please ensure the `session_dependency_key` and `engine_dependency_key` settings are unique across all configs.  Additionally, if you are using a custom `before_send` handler, ensure `session_scope_key` is unique.",
                        )
                    config.session_scope_key = claim_unique_key(used_scope_keys, config.session_scope_key)
                    config._rebuild_preset_before_send_handler()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                else:
                    used_scope_keys.add(config.session_scope_key)
            if not config.disable_di or manages_lifespan:
                config.engine_app_state_key = claim_unique_key(used_engine_state_keys, config.engine_app_state_key)
                config.session_maker_app_state_key = claim_unique_key(
                    used_session_maker_keys,
                    config.session_maker_app_state_key,
                )

    def _collect_app_enabled_configs(
        self,
        app_config: "AppConfig",
    ) -> tuple[
        list[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]],
        list[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]],
    ]:
        from advanced_alchemy.extensions.litestar.plugins import SQLAlchemyPlugin

        seen_self = False
        all_enabled: list[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]] = []
        prior_and_self_enabled: list[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]] = []
        for plugin in app_config.plugins:
            if plugin is self:
                seen_self = True
                enabled = [cfg for cfg in self.config if not cfg.disable_di]
                all_enabled.extend(enabled)
                prior_and_self_enabled.extend(enabled)
            elif isinstance(plugin, SQLAlchemyInitPlugin):
                enabled = [cfg for cfg in plugin.config if not cfg.disable_di]
                all_enabled.extend(enabled)
                if not seen_self:
                    prior_and_self_enabled.extend(enabled)
            elif seen_self and isinstance(plugin, SQLAlchemyPlugin):
                all_enabled.extend(cfg for cfg in plugin.config if not cfg.disable_di)
        if not seen_self:
            enabled = [cfg for cfg in self.config if not cfg.disable_di]
            all_enabled.extend(enabled)
            prior_and_self_enabled.extend(enabled)
        return all_enabled, prior_and_self_enabled

    def _validate_config(
        self,
        all_enabled_configs: Sequence[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]],
        prior_and_self_enabled_configs: Sequence[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]],
    ) -> None:
        engine_keys = {config.engine_dependency_key for config in all_enabled_configs}
        session_keys = {config.session_dependency_key for config in all_enabled_configs}
        scope_keys = {config.session_scope_key for config in prior_and_self_enabled_configs}
        has_dependency_collision = len(all_enabled_configs) > 1 and (
            len(engine_keys) != len(all_enabled_configs) or len(session_keys) != len(all_enabled_configs)
        )
        has_scope_collision = len(prior_and_self_enabled_configs) > 1 and len(scope_keys) != len(
            prior_and_self_enabled_configs
        )
        if has_dependency_collision or has_scope_collision:
            raise ImproperConfigurationError(
                detail="When using multiple configurations, please ensure the `session_dependency_key` and `engine_dependency_key` settings are unique across all configs.  Additionally, if you are using a custom `before_send` handler, ensure `session_scope_key` is unique.",
            )

    def on_app_init(self, app_config: "AppConfig") -> "AppConfig":
        """Configure application for use with SQLAlchemy.

        Args:
            app_config: The :class:`~litestar.config.app.AppConfig` instance.
        """
        self._deduplicate_config_keys(app_config)
        all_enabled_configs, prior_and_self_enabled_configs = self._collect_app_enabled_configs(app_config)
        self._validate_config(all_enabled_configs, prior_and_self_enabled_configs)

        namespace = signature_namespace_values.copy()
        from advanced_alchemy.extensions.litestar.plugins.serialization import merge_aa_litestar_type_encoders

        merge_aa_litestar_type_encoders(app_config, include_default_encoders=False)
        configure_exception_handler = False
        session_configs: list[tuple[str, str, bool]] = []
        async_configs: list[SQLAlchemyAsyncConfig] = []
        sync_configs: list[SQLAlchemySyncConfig] = []
        dependencies = cast("dict[Any, Any]", app_config.dependencies)
        app_scope = resolve_app_scope(app_config) if HAS_LITESTAR_PROVIDER else None
        handler_scope = resolve_handler_scope(app_config) if HAS_LITESTAR_PROVIDER else None
        for config in self.config:
            if config.set_default_exception_handler:
                configure_exception_handler = True
            namespace.update(config.signature_namespace)
            if resolve_manage_lifespan(disable_di=config.disable_di, manage_lifespan=config.manage_lifespan):
                app_config.lifespan.append(config.lifespan)  # pyright: ignore[reportUnknownMemberType]

            if config.disable_di:
                continue

            session_callable: Callable[..., Any] = (
                _build_session_provider_callable(config) if HAS_LITESTAR_PROVIDER else config.provide_session
            )
            dependencies.setdefault(
                config.engine_dependency_key,
                create_dependency_provider(
                    config.provide_engine,
                    key=config.engine_dependency_key,
                    sync_to_thread=False,
                    scope=app_scope,
                ),
            )
            dependencies.setdefault(
                config.session_dependency_key,
                create_dependency_provider(
                    session_callable,
                    key=config.session_dependency_key,
                    sync_to_thread=False,
                    scope=handler_scope,
                ),
            )
            app_config.before_send.append(cast("BeforeMessageSendHookHandler", config.before_send_handler))
            if isinstance(config, SQLAlchemyAsyncConfig):
                is_async = True
                async_configs.append(config)
            else:
                is_async = False
                sync_configs.append(config)
            session_configs.append(
                (
                    config.session_scope_key,
                    get_closed_session_scope_key(config.session_scope_key),
                    is_async,
                ),
            )
        if HAS_LITESTAR_PROVIDER:
            alias_scope = handler_scope or "handler"
            total_async_configs = sum(1 for cfg in all_enabled_configs if isinstance(cfg, SQLAlchemyAsyncConfig))
            total_sync_configs = sum(1 for cfg in all_enabled_configs if isinstance(cfg, SQLAlchemySyncConfig))
            type_aliases: list[tuple[type[Any], str]] = []
            if total_async_configs == 1 and len(async_configs) == 1:
                async_cfg = async_configs[0]
                type_aliases.extend(
                    (
                        (AsyncEngine, async_cfg.engine_dependency_key),
                        (AsyncSession, async_cfg.session_dependency_key),
                    ),
                )
            if total_sync_configs == 1 and len(sync_configs) == 1:
                sync_cfg = sync_configs[0]
                type_aliases.extend(
                    (
                        (Engine, sync_cfg.engine_dependency_key),
                        (Session, sync_cfg.session_dependency_key),
                    ),
                )
            for target_type, named_key in type_aliases:
                if target_type not in dependencies:
                    dependencies[target_type] = create_type_alias_provider(named_key, target_type, scope=alias_scope)
        if session_configs:
            app_config.middleware.insert(
                0,
                SQLAlchemySessionCleanupMiddleware(
                    session_configs=tuple(session_configs),
                ),
            )
        app_config.signature_namespace = {**namespace, **app_config.signature_namespace}
        if configure_exception_handler and not any(
            isinstance(exc, type) and issubclass(exc, RepositoryError)
            for exc in app_config.exception_handlers  # pyright: ignore[reportUnknownMemberType]
        ):
            app_config.exception_handlers.update({RepositoryError: exception_to_http_response})  # pyright: ignore[reportUnknownMemberType]

        return app_config


class SQLAlchemySessionCleanupMiddleware(ASGIMiddleware):
    """ASGI middleware that finalizes SQLAlchemy sessions left open on exit.

    The configured ``before_send`` hook handles transaction decisions on normal
    responses. Any session still active in scope when the call returns, raises, or
    is cancelled is rolled back and closed under a shielded cancel scope so
    ``after_rollback`` listeners run and pooled connections return to the pool. A
    session already closed on ``http.response.start`` is also finalized if a stream
    body opened a new transaction on it. Synchronous sessions finalize via
    :func:`litestar.concurrency.sync_to_thread` so the event loop is not blocked.
    An in-flight synchronous route handler abandoned under asyncio cancellation
    cannot be joined by this middleware.
    """

    __slots__ = ("session_configs",)
    scopes = (ScopeType.HTTP, ScopeType.WEBSOCKET)
    constraints = build_cleanup_middleware_constraints()

    def __init__(self, *, session_configs: tuple[tuple[str, str, bool], ...]) -> None:
        self.session_configs = session_configs

    async def handle(self, scope: "Scope", receive: "Receive", send: "Send", next_app: "ASGIApp") -> None:
        try:
            await next_app(scope, receive, send)
        finally:
            if scope["type"] in _CLEANUP_SCOPE_TYPES:
                namespace = get_aa_scope_namespace(scope)
                if namespace:
                    await self._finalize_remaining_sessions(namespace)

    async def _finalize_remaining_sessions(self, namespace: dict[str, Any]) -> None:
        pending: list[tuple[Any, bool]] = []
        for key, closed_key, is_async in self.session_configs:
            session = namespace.pop(key, None)
            closed_session = namespace.pop(closed_key, None)
            if session is not None:
                pending.append((session, is_async))
            elif closed_session is not None and closed_session.in_transaction():
                pending.append((closed_session, is_async))
        if not pending:
            return
        with CancelScope(shield=True):
            for session, is_async in pending:
                if is_async:
                    await finalize_async_session(session, should_commit=False, logger=logger)
                else:
                    try:
                        await finalize_sync_session_async(
                            session,
                            should_commit=False,
                            logger=logger,
                            run_sync=sync_to_thread,
                        )
                    except Exception:
                        logger.debug("Session close failed during cleanup", exc_info=True)

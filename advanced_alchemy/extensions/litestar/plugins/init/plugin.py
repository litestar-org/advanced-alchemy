import contextlib
import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Union, cast

from anyio import CancelScope
from litestar.concurrency import sync_to_thread
from litestar.connection import ASGIConnection
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.dto import DTOData
from litestar.middleware import DefineMiddleware
from litestar.params import SkipValidation
from litestar.plugins import CLIPlugin, InitPluginProtocol
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_scoped_session
from sqlalchemy.orm import Session, scoped_session

from advanced_alchemy.exceptions import ImproperConfigurationError, RepositoryError
from advanced_alchemy.extensions.litestar._di import (
    HAS_LITESTAR_PROVIDER,
    TypeDependency,
    create_dependency_provider,
    create_type_alias_provider,
)
from advanced_alchemy.extensions.litestar._utils import (
    get_aa_scope_namespace,
    get_closed_session_scope_key,
)
from advanced_alchemy.extensions.litestar.exception_handler import exception_to_http_response
from advanced_alchemy.extensions.litestar.plugins import _slots_base
from advanced_alchemy.extensions.litestar.plugins.init.config.asyncio import SQLAlchemyAsyncConfig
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
)

if TYPE_CHECKING:
    from click import Group
    from litestar.config.app import AppConfig
    from litestar.types import ASGIApp, BeforeMessageSendHookHandler, Receive, Scope, Send

    from advanced_alchemy.extensions.litestar.plugins.init.config.sync import SQLAlchemySyncConfig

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
    "SkipValidation": SkipValidation,
    "Sequence": Sequence,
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


class SQLAlchemyInitPlugin(InitPluginProtocol, CLIPlugin, _slots_base.SlotsBase):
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

        cli.add_command(database_group)

    def _validate_config(self) -> None:
        configs = self._config if isinstance(self._config, Sequence) else [self._config]
        scope_keys = {config.session_scope_key for config in configs}
        engine_keys = {config.engine_dependency_key for config in configs}
        session_keys = {config.session_dependency_key for config in configs}
        if len(configs) > 1 and any(len(i) != len(configs) for i in (scope_keys, engine_keys, session_keys)):
            raise ImproperConfigurationError(
                detail="When using multiple configurations, please ensure the `session_dependency_key` and `engine_dependency_key` settings are unique across all configs.  Additionally, iF you are using a custom `before_send` handler, ensure `session_scope_key` is unique.",
            )

    def on_app_init(self, app_config: "AppConfig") -> "AppConfig":
        """Configure application for use with SQLAlchemy.

        Args:
            app_config: The :class:`~litestar.config.app.AppConfig` instance.
        """
        self._validate_config()

        namespace = signature_namespace_values.copy()
        with contextlib.suppress(ImportError):
            from asyncpg.pgproto import pgproto  # pyright: ignore[reportMissingImports]

            namespace["pgproto.UUID"] = pgproto.UUID
        with contextlib.suppress(ImportError):
            import uuid_utils  # pyright: ignore[reportMissingImports]

            namespace["uuid_utils.UUID"] = uuid_utils.UUID  # pyright: ignore[reportUnknownMemberType]
        from advanced_alchemy.extensions.litestar.plugins.serialization import merge_aa_litestar_type_encoders

        merge_aa_litestar_type_encoders(app_config, include_default_encoders=False)
        configure_exception_handler = False
        session_configs: list[tuple[str, str, bool]] = []
        async_configs: list[SQLAlchemyAsyncConfig] = []
        sync_configs: list[SQLAlchemySyncConfig] = []
        dependencies = cast("dict[Any, Any]", app_config.dependencies)
        for config in self.config:
            if config.set_default_exception_handler:
                configure_exception_handler = True
            namespace.update(config.signature_namespace)
            app_config.lifespan.append(config.lifespan)  # pyright: ignore[reportUnknownMemberType]

            session_callable: Callable[..., Any] = (
                _build_session_provider_callable(config) if HAS_LITESTAR_PROVIDER else config.provide_session
            )
            dependencies.update(
                {
                    config.engine_dependency_key: create_dependency_provider(
                        config.provide_engine,
                        key=config.engine_dependency_key,
                        sync_to_thread=False,
                        scope="handler" if HAS_LITESTAR_PROVIDER else None,
                    ),
                    config.session_dependency_key: create_dependency_provider(
                        session_callable,
                        key=config.session_dependency_key,
                        sync_to_thread=False,
                        scope="handler" if HAS_LITESTAR_PROVIDER else None,
                    ),
                },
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
            if len(async_configs) == 1:
                async_cfg = async_configs[0]
                async_aliases: tuple[tuple[type[Any], str], ...] = (
                    (AsyncEngine, async_cfg.engine_dependency_key),
                    (AsyncSession, async_cfg.session_dependency_key),
                )
                for target_type, named_key in async_aliases:
                    if target_type not in dependencies:
                        dependencies[target_type] = create_type_alias_provider(named_key, target_type)
            if len(sync_configs) == 1:
                sync_cfg = sync_configs[0]
                sync_aliases: tuple[tuple[type[Any], str], ...] = (
                    (Engine, sync_cfg.engine_dependency_key),
                    (Session, sync_cfg.session_dependency_key),
                )
                for target_type, named_key in sync_aliases:
                    if target_type not in dependencies:
                        dependencies[target_type] = create_type_alias_provider(named_key, target_type)
        if session_configs:
            app_config.middleware.insert(
                0,
                DefineMiddleware(
                    SQLAlchemySessionCleanupMiddleware,
                    session_configs=tuple(session_configs),
                ),
            )
        app_config.signature_namespace.update(namespace)
        if configure_exception_handler and not any(
            isinstance(exc, type) and issubclass(exc, RepositoryError)
            for exc in app_config.exception_handlers  # pyright: ignore[reportUnknownMemberType]
        ):
            app_config.exception_handlers.update({RepositoryError: exception_to_http_response})  # pyright: ignore[reportUnknownMemberType]

        return app_config


class SQLAlchemySessionCleanupMiddleware:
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

    __slots__ = ("app", "session_configs")

    def __init__(self, app: "ASGIApp", *, session_configs: tuple[tuple[str, str, bool], ...]) -> None:
        self.app = app
        self.session_configs = session_configs

    async def __call__(self, scope: "Scope", receive: "Receive", send: "Send") -> None:
        try:
            await self.app(scope, receive, send)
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

import contextlib
import logging
from collections.abc import Sequence
from inspect import isawaitable
from typing import TYPE_CHECKING, Any, Union, cast

from anyio import CancelScope
from litestar.di import NamedDependency, Provide
from litestar.dto import DTOData
from litestar.middleware import DefineMiddleware
from litestar.params import SkipValidation
from litestar.plugins import CLIPlugin, InitPluginProtocol
from sqlalchemy.ext.asyncio import AsyncSession, async_scoped_session
from sqlalchemy.orm import Session, scoped_session

from advanced_alchemy.exceptions import ImproperConfigurationError, RepositoryError
from advanced_alchemy.extensions.litestar._utils import get_aa_scope_state
from advanced_alchemy.extensions.litestar.exception_handler import exception_to_http_response
from advanced_alchemy.extensions.litestar.plugins import _slots_base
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
from advanced_alchemy.utils.dependencies import CursorDefaults, resolve_cursor_defaults

if TYPE_CHECKING:
    from click import Group
    from litestar.config.app import AppConfig
    from litestar.types import ASGIApp, BeforeMessageSendHookHandler, Receive, Scope, Send

    from advanced_alchemy.extensions.litestar.plugins.init.config import SQLAlchemyAsyncConfig, SQLAlchemySyncConfig

__all__ = ("SQLAlchemyInitPlugin",)


logger = logging.getLogger(__name__)


def _session_cleanup_middleware(app: "ASGIApp", *, session_scope_keys: tuple[str, ...]) -> "ASGIApp":
    async def cleanup_on_exit(scope: "Scope", receive: "Receive", send: "Send") -> None:
        try:
            await app(scope, receive, send)
        finally:
            if scope["type"] in {"http", "websocket"}:
                with CancelScope(shield=True):
                    for key in session_scope_keys:
                        session = cast("Union[Session, AsyncSession, None]", get_aa_scope_state(scope, key, pop=True))
                        if session is None:
                            continue
                        # The before-send hook owns transaction handling and usually closes the session.
                        try:
                            close_result = session.close()
                            if isawaitable(close_result):
                                await close_result
                        except Exception:
                            logger.debug("Session close failed during cleanup", exc_info=True)

    return cleanup_on_exit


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
        for config in self.config:
            if config.set_default_exception_handler:
                configure_exception_handler = True
            namespace.update(config.signature_namespace)
            app_config.lifespan.append(config.lifespan)  # pyright: ignore[reportUnknownMemberType]

            app_config.dependencies.update(
                {
                    config.engine_dependency_key: Provide(config.provide_engine, sync_to_thread=False),
                    config.session_dependency_key: Provide(config.provide_session, sync_to_thread=False),
                },
            )
            app_config.before_send.append(cast("BeforeMessageSendHookHandler", config.before_send_handler))
        if self.config:
            app_config.middleware.insert(
                0,
                DefineMiddleware(
                    _session_cleanup_middleware,
                    session_scope_keys=tuple(config.session_scope_key for config in self.config),
                ),
            )
        app_config.signature_namespace.update(namespace)
        if configure_exception_handler and not any(
            isinstance(exc, type) and issubclass(exc, RepositoryError)
            for exc in app_config.exception_handlers  # pyright: ignore[reportUnknownMemberType]
        ):
            app_config.exception_handlers.update({RepositoryError: exception_to_http_response})  # pyright: ignore[reportUnknownMemberType]

        return app_config

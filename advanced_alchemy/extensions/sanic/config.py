"""Configuration classes for Sanic integration.

This module provides configuration classes for integrating SQLAlchemy with Sanic applications,
including both synchronous and asynchronous database configurations.
"""

import asyncio
import contextlib
import functools
import inspect as pyinspect
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Optional, cast

from sanic import Request, Sanic
from sanic.response import BaseHTTPResponse, HTTPResponse, ResponseStream
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from advanced_alchemy.exceptions import ImproperConfigurationError

try:
    from sanic_ext import Extend

    SANIC_INSTALLED = True
except ModuleNotFoundError:  # pragma: no cover
    SANIC_INSTALLED = False  # pyright: ignore[reportConstantRedefinition]
    Extend = type("Extend", (), {})  # type: ignore

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, sessionmaker
from typing_extensions import Literal

from advanced_alchemy.base import metadata_registry
from advanced_alchemy.config import EngineConfig as _EngineConfig
from advanced_alchemy.config.asyncio import SQLAlchemyAsyncConfig as _SQLAlchemyAsyncConfig
from advanced_alchemy.config.sync import SQLAlchemySyncConfig as _SQLAlchemySyncConfig
from advanced_alchemy.routing.context import reset_routing_context
from advanced_alchemy.routing.maker import dispose_session_maker_async, dispose_session_maker_sync
from advanced_alchemy.utils.dependencies import (
    claim_unique_attr_key,
    finalize_async_session,
    finalize_sync_session_async,
    should_commit_for_status,
)
from advanced_alchemy.utils.serialization import decode_json, encode_json, schema_dump

if TYPE_CHECKING:
    from collections.abc import Awaitable

logger = logging.getLogger("advanced_alchemy.extensions.sanic")


def _echo(message: str) -> None:  # pragma: no cover
    """Output a status message using Click when installed, falling back to logging."""
    try:
        from click import echo
    except ImportError:
        logger.info(message)
    else:
        echo(message)


def serializer(value: Any) -> str:
    """Serialize JSON field values.

    Encodes plain ``dict`` and ``list`` inputs directly via :func:`encode_json`, and delegates
    other values to :func:`schema_dump` before encoding.

    Args:
        value: Any JSON serializable value.

    Returns:
        str: JSON string representation of the value.
    """
    if type(value) is dict or isinstance(value, list):
        return encode_json(value)
    return encode_json(schema_dump(value))


async def _error_response(app: "Sanic[Any, Any]", request: "Request", exc: Exception) -> "HTTPResponse":
    """Build the application's error response for ``exc``, awaiting async exception handlers."""
    response: Any = app.error_handler.response(request, exc)  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
    if pyinspect.isawaitable(response):
        response = await response
    return cast("HTTPResponse", response)


def _wrap_streaming_fn(
    raw_response: "ResponseStream",
    cleanup: "Callable[[bool], Awaitable[None]]",
) -> None:
    """Wrap ``raw_response.streaming_fn`` so session cleanup runs after streaming finishes or fails."""
    original_streaming_fn: Optional[Callable[[Any], Awaitable[Any]]] = raw_response.streaming_fn
    if original_streaming_fn is None:
        return

    async def wrapped_streaming_fn(stream_response: Any) -> None:
        stream_failed = False
        try:
            await original_streaming_fn(stream_response)
        except BaseException:
            stream_failed = True
            raise
        finally:
            await cleanup(stream_failed)

    raw_response.streaming_fn = wrapped_streaming_fn


@dataclass
class EngineConfig(_EngineConfig):
    """Configuration for SQLAlchemy's Engine.

    This class extends the base EngineConfig with Sanic-specific JSON serialization options.

    For details see: https://docs.sqlalchemy.org/en/20/core/engines.html

    Attributes:
        json_deserializer: Callable for converting JSON strings to Python objects.
        json_serializer: Callable for converting Python objects to JSON strings.
    """

    json_deserializer: Callable[[str], Any] = decode_json
    """For dialects that support the :class:`~sqlalchemy.types.JSON` datatype, this is a Python callable that will
    convert a JSON string to a Python object.  But default, this uses the built-in serializers."""
    json_serializer: Callable[[Any], str] = serializer
    """For dialects that support the JSON datatype, this is a Python callable that will render a given object as JSON.
    By default, By default, the built-in serializer is used."""


@dataclass(repr=False)
class SQLAlchemyAsyncConfig(_SQLAlchemyAsyncConfig):
    """SQLAlchemy Async config for Sanic."""

    _app: "Optional[Sanic[Any, Any]]" = None
    """The Sanic application instance."""
    commit_mode: Literal["manual", "autocommit", "autocommit_include_redirect"] = "manual"
    """The commit mode to use for database sessions."""
    engine_key: str = "db_engine"
    """Key to use for the dependency injection of database engines."""
    session_key: str = "db_session"
    """Key to use for the dependency injection of database sessions."""
    session_maker_key: str = "session_maker_class"
    """Key under which to store the SQLAlchemy :class:`sessionmaker <sqlalchemy.orm.sessionmaker>` in the application state instance.
    """

    engine_config: EngineConfig = field(default_factory=EngineConfig)  # pyright: ignore[reportIncompatibleVariableOverride]
    """Configuration for the SQLAlchemy engine.

    The configuration options are documented in the SQLAlchemy documentation.
    """

    async def create_all_metadata(self) -> None:  # pragma: no cover
        """Create all metadata tables in the database."""
        if self.engine_instance is None:
            self.engine_instance = self.get_engine()
        async with self.engine_instance.begin() as conn:
            try:
                await conn.run_sync(
                    metadata_registry.get(None if self.bind_key == "default" else self.bind_key).create_all
                )
                await conn.commit()
            except OperationalError as exc:
                _echo(f" * Could not create target metadata. Reason: {exc}")
            else:
                _echo(" * Created target metadata.")

    @property
    def app(self) -> "Sanic[Any, Any]":
        """The Sanic application instance.

        Raises:
            ImproperConfigurationError: If the application is not initialized.
        """
        if self._app is None:
            msg = "The Sanic application instance is not set."
            raise ImproperConfigurationError(msg)
        return self._app

    def init_app(self, app: "Sanic[Any, Any]", bootstrap: "Extend") -> None:  # pyright: ignore[reportUnknownParameterType,reportInvalidTypeForm]
        """Initialize the Sanic application with this configuration.

        Args:
            app: The Sanic application instance.
            bootstrap: The Sanic extension bootstrap.
        """
        self._app = app
        self.bind_key = self.bind_key or "default"
        _ = self.create_session_maker()
        self.session_key = claim_unique_attr_key(app.ctx, f"advanced_alchemy_async_session_{self.session_key}")
        self.engine_key = claim_unique_attr_key(app.ctx, f"advanced_alchemy_async_engine_{self.engine_key}")
        self.session_maker_key = claim_unique_attr_key(
            app.ctx, f"advanced_alchemy_async_session_maker_{self.session_maker_key}"
        )
        self.startup(bootstrap)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType]

    def startup(self, bootstrap: "Extend") -> None:  # pyright: ignore[reportUnknownParameterType,reportInvalidTypeForm]
        """Initialize the Sanic application with this configuration.

        Args:
            bootstrap: The Sanic extension bootstrap.
        """

        @self.app.before_server_start  # pyright: ignore[reportUnknownMemberType]
        async def on_startup(_: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            setattr(self.app.ctx, self.engine_key, self.get_engine())  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            setattr(self.app.ctx, self.session_maker_key, self.create_session_maker())  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            bootstrap.add_dependency(  # pyright: ignore[reportUnknownMemberType]
                AsyncEngine,
                self.get_engine_from_request,
            )
            bootstrap.add_dependency(  # pyright: ignore[reportUnknownMemberType]
                async_sessionmaker[AsyncSession],
                self.get_sessionmaker_from_request,
            )
            bootstrap.add_dependency(  # pyright: ignore[reportUnknownMemberType]
                AsyncSession,
                self.get_session_from_request,
            )
            await self.on_startup()

        @self.app.after_server_stop  # pyright: ignore[reportUnknownMemberType]
        async def on_shutdown(_: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            if self.engine_instance is not None:
                await self.engine_instance.dispose()
            await dispose_session_maker_async(self.session_maker)
            if hasattr(self.app.ctx, self.engine_key):  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
                delattr(self.app.ctx, self.engine_key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            if hasattr(self.app.ctx, self.session_maker_key):  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
                delattr(self.app.ctx, self.session_maker_key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]

        @self.app.middleware("request")  # pyright: ignore[reportUnknownMemberType]
        async def on_request(_request: Request) -> None:  # pyright: ignore[reportUnusedFunction]
            reset_routing_context()

        @self.app.middleware("response")  # pyright: ignore[reportUnknownMemberType]
        async def on_response(request: Request, response: BaseHTTPResponse) -> Optional[HTTPResponse]:  # pyright: ignore[reportUnusedFunction]
            raw_response: Any = response
            if isinstance(raw_response, ResponseStream):
                return await self._handle_streaming_response(request, raw_response)
            session = cast("Optional[AsyncSession]", getattr(request.ctx, self.session_key, None))
            if session is not None:
                try:
                    await self.session_handler(session=session, request=request, response=response)
                except Exception as exc:  # noqa: BLE001
                    return await _error_response(self.app, request, exc)
            return None

        self._register_lifecycle_complete_signal(self.app)

    async def on_startup(self) -> None:
        """Initialize the Sanic application with this configuration."""
        if self.create_all:
            await self.create_all_metadata()

    def create_session_maker(self) -> Callable[[], "AsyncSession"]:
        """Get a session maker. If none exists yet, create one.

        Preserves ``engine_instance`` caching and then delegates to the
        base-class implementation so configured session listeners for file
        objects, timestamps, and cache invalidation are registered.

        Returns:
            Callable[[], Session]: Session factory used by the plugin.
        """
        if self.session_maker:
            return self.session_maker
        if self.engine_instance is None and self.routing_config is None:
            self.engine_instance = self.get_engine()
        return super().create_session_maker()

    async def session_handler(
        self, session: "AsyncSession", request: "Request", response: "BaseHTTPResponse"
    ) -> None:  # pragma: no cover
        """Handles the session after a request is processed.

        Applies the commit strategy and ensures the session is closed. Commit failures on
        successful responses are logged at ERROR, rolled back, and re-raised so callers do
        not receive a false success response.

        Args:
            session (sqlalchemy.ext.asyncio.AsyncSession):
                The database session.
            request (sanic.Request):
                The incoming HTTP request.
            response (sanic.response.BaseHTTPResponse):
                The outgoing HTTP response.
        """
        should_commit = should_commit_for_status(self.commit_mode, response.status)
        try:
            await finalize_async_session(session, should_commit=should_commit, logger=logger)
        finally:
            self._clear_request_session(request)

    def _register_lifecycle_complete_signal(self, app: "Sanic[Any, Any]") -> None:
        registered_attr = f"_aa_complete_signal_{id(self)}"
        if getattr(app.ctx, registered_attr, False) is True:
            return
        setattr(app.ctx, registered_attr, True)

        @app.signal("http.lifecycle.complete")  # pyright: ignore[reportUnknownMemberType]
        async def on_complete(conn_info: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            await self._cleanup_request_from_conn_info(conn_info)

    async def _handle_streaming_response(
        self, request: "Request", raw_response: "ResponseStream"
    ) -> Optional[HTTPResponse]:
        session = cast("Optional[AsyncSession]", getattr(request.ctx, self.session_key, None))
        finalized_before_stream = False
        if session is not None:
            should_commit = should_commit_for_status(self.commit_mode, raw_response.status)
            try:
                await finalize_async_session(session, should_commit=should_commit, logger=logger, close=False)
            except Exception as exc:  # noqa: BLE001
                await self._cleanup_request_session(request)
                return await _error_response(self.app, request, exc)
            finalized_before_stream = True
        _wrap_streaming_fn(
            raw_response,
            lambda failed: self._cleanup_request_session(
                request,
                finalized=finalized_before_stream,
                status_code=raw_response.status,
                failed=failed,
            ),
        )
        return None

    async def _cleanup_request_session(
        self,
        request: "Request",
        *,
        finalized: bool = False,
        status_code: Optional[int] = None,
        failed: bool = False,
    ) -> None:
        session = cast("Optional[AsyncSession]", getattr(request.ctx, self.session_key, None))
        try:
            if session is not None:
                if finalized and not session.in_transaction():
                    try:
                        await session.close()
                    except Exception:
                        logger.debug("Session close failed during cleanup", exc_info=True)
                else:
                    should_commit = (
                        not failed
                        and status_code is not None
                        and should_commit_for_status(self.commit_mode, status_code)
                    )
                    await finalize_async_session(session, should_commit=should_commit, logger=logger)
        finally:
            self._clear_request_session(request)

    async def _cleanup_request_from_conn_info(self, conn_info: Any) -> None:
        conn_ctx = getattr(conn_info, "ctx", None)
        request = cast("Optional[Request]", getattr(conn_ctx, self.session_key, None)) if conn_ctx is not None else None
        if conn_ctx is not None:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(conn_ctx, self.session_key)
        if request is not None:
            await self._cleanup_request_session(request)

    def _clear_request_session(self, request: "Request") -> None:
        with contextlib.suppress(AttributeError, KeyError):
            delattr(request.ctx, self.session_key)
        conn_ctx = getattr(getattr(request, "conn_info", None), "ctx", None)
        if conn_ctx is not None:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(conn_ctx, self.session_key)

    def get_engine_from_request(self, request: "Request") -> AsyncEngine:
        """Retrieve the engine from the request context.

        Args:
            request (sanic.Request): The incoming request.

        Returns:
            AsyncEngine: The SQLAlchemy engine.
        """
        return cast("AsyncEngine", getattr(request.app.ctx, self.engine_key, self.get_engine()))  # pragma: no cover

    def get_sessionmaker_from_request(self, request: "Request") -> async_sessionmaker[AsyncSession]:
        """Retrieve the session maker from the request context.

        Args:
            request (sanic.Request): The incoming request.

        Returns:
            SessionMakerT: The session maker.
        """
        return cast(
            "async_sessionmaker[AsyncSession]", getattr(request.app.ctx, self.session_maker_key, None)
        )  # pragma: no cover

    def get_session_from_request(self, request: Request) -> AsyncSession:
        """Retrieve the session from the request context.

        Args:
            request (sanic.Request): The incoming request.

        Returns:
            SessionT: The session associated with the request.
        """
        session = cast("Optional[AsyncSession]", getattr(request.ctx, self.session_key, None))
        if session is None:
            reset_routing_context()
            session_maker = self.get_sessionmaker_from_request(request) or self.create_session_maker()
            session = session_maker()
            setattr(request.ctx, self.session_key, session)
            conn_ctx = getattr(getattr(request, "conn_info", None), "ctx", None)
            if conn_ctx is not None:
                setattr(conn_ctx, self.session_key, request)
        return session

    async def close_engine(self) -> None:  # pragma: no cover
        """Close the engine."""
        if self.engine_instance is not None:
            await self.engine_instance.dispose()
        await dispose_session_maker_async(self.session_maker)

    async def on_shutdown(self) -> None:  # pragma: no cover
        """Handles the shutdown event by disposing of the SQLAlchemy engine.

        Ensures that all connections are properly closed during application shutdown.

        """
        await self.close_engine()
        if hasattr(self.app.ctx, self.engine_key):  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            delattr(self.app.ctx, self.engine_key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
        if hasattr(self.app.ctx, self.session_maker_key):  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            delattr(self.app.ctx, self.session_maker_key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]


@dataclass(repr=False)
class SQLAlchemySyncConfig(_SQLAlchemySyncConfig):
    """SQLAlchemy Sync config for Starlette."""

    _app: "Optional[Sanic[Any, Any]]" = None
    """The Sanic application instance."""
    commit_mode: Literal["manual", "autocommit", "autocommit_include_redirect"] = "manual"
    """The commit mode to use for database sessions."""
    engine_key: str = "db_engine"
    """Key to use for the dependency injection of database engines."""
    session_key: str = "db_session"
    """Key to use for the dependency injection of database sessions."""
    session_maker_key: str = "session_maker_class"
    """Key under which to store the SQLAlchemy :class:`sessionmaker <sqlalchemy.orm.sessionmaker>` in the application state instance.
    """

    engine_config: EngineConfig = field(default_factory=EngineConfig)  # pyright: ignore[reportIncompatibleVariableOverride]
    """Configuration for the SQLAlchemy engine.

    The configuration options are documented in the SQLAlchemy documentation.
    """

    @property
    def app(self) -> "Sanic[Any, Any]":
        """The Sanic application instance.

        Raises:
            ImproperConfigurationError: If the application is not initialized.
        """
        if self._app is None:
            msg = "The Sanic application instance is not set."
            raise ImproperConfigurationError(msg)
        return self._app

    async def create_all_metadata(self) -> None:  # pragma: no cover
        """Create all metadata tables in the database."""
        if self.engine_instance is None:
            self.engine_instance = self.get_engine()
        with self.engine_instance.begin() as conn:
            try:
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None, metadata_registry.get(None if self.bind_key == "default" else self.bind_key).create_all, conn
                )
            except OperationalError as exc:
                _echo(f" * Could not create target metadata. Reason: {exc}")

    def init_app(self, app: "Sanic[Any, Any]", bootstrap: "Extend") -> None:  # pyright: ignore[reportUnknownParameterType,reportInvalidTypeForm]
        """Initialize the Sanic application with this configuration.

        Args:
            app: The Sanic application instance.
            bootstrap: The Sanic extension bootstrap.
        """
        self._app = app
        self.bind_key = self.bind_key or "default"
        _ = self.create_session_maker()
        self.session_key = claim_unique_attr_key(app.ctx, f"advanced_alchemy_sync_session_{self.session_key}")
        self.engine_key = claim_unique_attr_key(app.ctx, f"advanced_alchemy_sync_engine_{self.engine_key}")
        self.session_maker_key = claim_unique_attr_key(
            app.ctx, f"advanced_alchemy_sync_session_maker_{self.session_maker_key}"
        )
        self.startup(bootstrap)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType]

    def startup(self, bootstrap: "Extend") -> None:  # pyright: ignore[reportUnknownParameterType,reportInvalidTypeForm]
        """Initialize the Sanic application with this configuration.

        Args:
            bootstrap: The Sanic extension bootstrap.
        """

        @self.app.before_server_start  # pyright: ignore[reportUnknownMemberType]
        async def on_startup(_: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            setattr(self.app.ctx, self.engine_key, self.get_engine())  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            setattr(self.app.ctx, self.session_maker_key, self.create_session_maker())  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            bootstrap.add_dependency(  # pyright: ignore[reportUnknownMemberType]
                Engine,
                self.get_engine_from_request,
            )
            bootstrap.add_dependency(  # pyright: ignore[reportUnknownMemberType]
                sessionmaker[Session],
                self.get_sessionmaker_from_request,
            )
            bootstrap.add_dependency(  # pyright: ignore[reportUnknownMemberType]
                Session,
                self.get_session_from_request,
            )
            await self.on_startup()

        @self.app.after_server_stop  # pyright: ignore[reportUnknownMemberType]
        async def on_shutdown(_: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            await self.on_shutdown()

        @self.app.middleware("request")  # pyright: ignore[reportUnknownMemberType]
        async def on_request(_request: Request) -> None:  # pyright: ignore[reportUnusedFunction]
            reset_routing_context()

        @self.app.middleware("response")  # pyright: ignore[reportUnknownMemberType]
        async def on_response(request: Request, response: BaseHTTPResponse) -> Optional[HTTPResponse]:  # pyright: ignore[reportUnusedFunction]
            raw_response: Any = response
            if isinstance(raw_response, ResponseStream):
                return await self._handle_streaming_response(request, raw_response)
            session = cast("Optional[Session]", getattr(request.ctx, self.session_key, None))
            if session is not None:
                try:
                    await self.session_handler(session=session, request=request, response=response)
                except Exception as exc:  # noqa: BLE001
                    return await _error_response(self.app, request, exc)
            return None

        self._register_lifecycle_complete_signal(self.app)

    async def on_startup(self) -> None:
        """Initialize the Sanic application with this configuration."""
        if self.create_all:
            await self.create_all_metadata()

    def create_session_maker(self) -> Callable[[], "Session"]:
        """Get a session maker. If none exists yet, create one.

        Preserves ``engine_instance`` caching and then delegates to the
        base-class implementation so configured session listeners are
        registered.

        Returns:
            Callable[[], Session]: Session factory used by the plugin.
        """
        if self.session_maker:
            return self.session_maker
        if self.engine_instance is None and self.routing_config is None:
            self.engine_instance = self.get_engine()
        return super().create_session_maker()

    async def session_handler(
        self, session: "Session", request: "Request", response: "BaseHTTPResponse"
    ) -> None:  # pragma: no cover
        """Handles the session after a request is processed.

        Applies the commit strategy and ensures the session is closed. Commit failures on
        successful responses are logged at ERROR, rolled back, and re-raised so callers do
        not receive a false success response.

        Args:
            session (sqlalchemy.orm.Session):
                The database session.
            request (sanic.Request):
                The incoming HTTP request.
            response (sanic.response.BaseHTTPResponse):
                The outgoing HTTP response.
        """
        loop = asyncio.get_running_loop()
        should_commit = should_commit_for_status(self.commit_mode, response.status)
        try:
            await finalize_sync_session_async(
                session,
                should_commit=should_commit,
                logger=logger,
                run_sync=functools.partial(loop.run_in_executor, None),
            )
        finally:
            self._clear_request_session(request)

    def _register_lifecycle_complete_signal(self, app: "Sanic[Any, Any]") -> None:
        registered_attr = f"_aa_complete_signal_{id(self)}"
        if getattr(app.ctx, registered_attr, False) is True:
            return
        setattr(app.ctx, registered_attr, True)

        @app.signal("http.lifecycle.complete")  # pyright: ignore[reportUnknownMemberType]
        async def on_complete(conn_info: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            await self._cleanup_request_from_conn_info(conn_info)

    async def _handle_streaming_response(
        self, request: "Request", raw_response: "ResponseStream"
    ) -> Optional[HTTPResponse]:
        session = cast("Optional[Session]", getattr(request.ctx, self.session_key, None))
        finalized_before_stream = False
        if session is not None:
            loop = asyncio.get_running_loop()
            should_commit = should_commit_for_status(self.commit_mode, raw_response.status)
            try:
                await finalize_sync_session_async(
                    session,
                    should_commit=should_commit,
                    logger=logger,
                    run_sync=functools.partial(loop.run_in_executor, None),
                    close=False,
                )
            except Exception as exc:  # noqa: BLE001
                await self._cleanup_request_session(request)
                return await _error_response(self.app, request, exc)
            finalized_before_stream = True
        _wrap_streaming_fn(
            raw_response,
            lambda failed: self._cleanup_request_session(
                request,
                finalized=finalized_before_stream,
                status_code=raw_response.status,
                failed=failed,
            ),
        )
        return None

    async def _cleanup_request_session(
        self,
        request: "Request",
        *,
        finalized: bool = False,
        status_code: Optional[int] = None,
        failed: bool = False,
    ) -> None:
        session = cast("Optional[Session]", getattr(request.ctx, self.session_key, None))
        try:
            if session is not None:
                loop = asyncio.get_running_loop()
                if finalized and not session.in_transaction():
                    try:
                        await loop.run_in_executor(None, session.close)
                    except Exception:
                        logger.debug("Session close failed during cleanup", exc_info=True)
                else:
                    should_commit = (
                        not failed
                        and status_code is not None
                        and should_commit_for_status(self.commit_mode, status_code)
                    )
                    await finalize_sync_session_async(
                        session,
                        should_commit=should_commit,
                        logger=logger,
                        run_sync=functools.partial(loop.run_in_executor, None),
                    )
        finally:
            self._clear_request_session(request)

    async def _cleanup_request_from_conn_info(self, conn_info: Any) -> None:
        conn_ctx = getattr(conn_info, "ctx", None)
        request = cast("Optional[Request]", getattr(conn_ctx, self.session_key, None)) if conn_ctx is not None else None
        if conn_ctx is not None:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(conn_ctx, self.session_key)
        if request is not None:
            await self._cleanup_request_session(request)

    def _clear_request_session(self, request: "Request") -> None:
        with contextlib.suppress(AttributeError, KeyError):
            delattr(request.ctx, self.session_key)
        conn_ctx = getattr(getattr(request, "conn_info", None), "ctx", None)
        if conn_ctx is not None:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(conn_ctx, self.session_key)

    def get_engine_from_request(self, request: Request) -> "AsyncEngine":
        """Retrieve the engine from the request context.

        Args:
            request (sanic.Request): The incoming request.

        Returns:
            AsyncEngine: The SQLAlchemy engine.
        """
        return cast("AsyncEngine", getattr(request.app.ctx, self.engine_key, self.get_engine()))  # pragma: no cover

    def get_sessionmaker_from_request(self, request: Request) -> sessionmaker[Session]:
        """Retrieve the session maker from the request context.

        Args:
            request (sanic.Request): The incoming request.

        Returns:
            SessionMakerT: The session maker.
        """
        return cast("sessionmaker[Session]", getattr(request.app.ctx, self.session_maker_key, None))  # pragma: no cover

    def get_session_from_request(self, request: Request) -> "Session":
        """Retrieve the session from the request context.

        Args:
            request (sanic.Request): The incoming request.

        Returns:
            SessionT: The session associated with the request.
        """
        session = cast("Optional[Session]", getattr(request.ctx, self.session_key, None))
        if session is None:
            reset_routing_context()
            session_maker = self.get_sessionmaker_from_request(request) or self.create_session_maker()
            session = session_maker()
            setattr(request.ctx, self.session_key, session)
            conn_ctx = getattr(getattr(request, "conn_info", None), "ctx", None)
            if conn_ctx is not None:
                setattr(conn_ctx, self.session_key, request)
        return session

    async def close_engine(self) -> None:  # pragma: no cover
        """Close the engine."""
        loop = asyncio.get_event_loop()
        if self.engine_instance is not None:
            await loop.run_in_executor(None, self.engine_instance.dispose)
        if self.session_maker is not None:
            await loop.run_in_executor(None, dispose_session_maker_sync, self.session_maker)

    async def on_shutdown(self) -> None:  # pragma: no cover
        """Handles the shutdown event by disposing of the SQLAlchemy engine.

        Ensures that all connections are properly closed during application shutdown.
        """
        await self.close_engine()
        if hasattr(self.app.ctx, self.engine_key):  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            delattr(self.app.ctx, self.engine_key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
        if hasattr(self.app.ctx, self.session_maker_key):  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]
            delattr(self.app.ctx, self.session_maker_key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportOptionalMemberAccess]

"""Configuration classes for Sanic integration.

This module provides configuration classes for integrating SQLAlchemy with Sanic applications,
including both synchronous and asynchronous database configurations.
"""

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, cast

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
from advanced_alchemy.utils.serialization import decode_json, encode_json, schema_dump

logger = logging.getLogger("advanced_alchemy.extensions.sanic")


def _echo(message: str) -> None:  # pragma: no cover
    """Output a status message using Click when installed, falling back to logging."""
    try:
        from click import echo
    except ImportError:
        logger.info(message)
    else:
        echo(message)


def _make_unique_context_key(app: "Sanic[Any, Any]", key: str) -> str:  # pragma: no cover
    """Generates a unique context key for the Sanic application.

    Ensures that the key does not already exist in the application's state
    and reserves it immediately so multiple configs on the same app do not collide.

    Args:
        app (sanic.Sanic): The Sanic application instance.
        key (str): The base key name.

    Returns:
        str: A unique key name.
    """
    claimed: set[str] = getattr(app.ctx, "_advanced_alchemy_claimed_keys", None) or set()
    if not hasattr(app.ctx, "_advanced_alchemy_claimed_keys"):
        setattr(app.ctx, "_advanced_alchemy_claimed_keys", claimed)
    i = 0
    while True:
        if key not in claimed and not hasattr(app.ctx, key):
            claimed.add(key)
            return key
        key = f"{key}_{i}"
        i += 1


def serializer(value: Any) -> str:
    """Serialize JSON field values.

    Args:
        value: Any JSON serializable value.

    Returns:
        str: JSON string representation of the value.
    """
    return encode_json(schema_dump(value))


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


@dataclass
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
        self.session_key = _make_unique_context_key(app, f"advanced_alchemy_async_session_{self.session_key}")
        self.engine_key = _make_unique_context_key(app, f"advanced_alchemy_async_engine_{self.engine_key}")
        self.session_maker_key = _make_unique_context_key(
            app, f"advanced_alchemy_async_session_maker_{self.session_maker_key}"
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
                original_streaming_fn = raw_response.streaming_fn
                if original_streaming_fn is not None:

                    async def wrapped_streaming_fn(stream_response: Any) -> None:
                        try:
                            await original_streaming_fn(stream_response)
                        finally:
                            await self._cleanup_request_session(request)

                    raw_response.streaming_fn = wrapped_streaming_fn
                return None
            session = cast("Optional[AsyncSession]", getattr(request.ctx, self.session_key, None))
            if session is not None:
                try:
                    await self.session_handler(session=session, request=request, response=response)
                except Exception as exc:  # noqa: BLE001
                    return cast(
                        "HTTPResponse",
                        self.app.error_handler.response(request, exc),  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
                    )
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
        if self.engine_instance is None:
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
        should_commit = (self.commit_mode == "autocommit" and 200 <= response.status < 300) or (  # noqa: PLR2004
            self.commit_mode == "autocommit_include_redirect" and 200 <= response.status < 400  # noqa: PLR2004
        )
        try:
            if should_commit:
                try:
                    await session.commit()
                except Exception:
                    logger.exception("Session commit failed during response handling")
                    try:
                        await session.rollback()
                    except Exception:
                        logger.debug("Session rollback failed after commit error", exc_info=True)
                    raise
            else:
                try:
                    await session.rollback()
                except Exception:
                    logger.debug("Session rollback failed during cleanup", exc_info=True)
        finally:
            try:
                await session.close()
            except Exception:
                logger.debug("Session close failed during cleanup", exc_info=True)
            self._clear_request_session(request)

    def _register_lifecycle_complete_signal(self, app: "Sanic[Any, Any]") -> None:
        registered_attr = f"_aa_complete_signal_{id(self)}"
        if getattr(app.ctx, registered_attr, False) is True:
            return
        setattr(app.ctx, registered_attr, True)

        @app.signal("http.lifecycle.complete")  # pyright: ignore[reportUnknownMemberType]
        async def on_complete(conn_info: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            await self._cleanup_request_from_conn_info(conn_info)

    async def _cleanup_request_session(self, request: "Request") -> None:
        session = cast("Optional[AsyncSession]", getattr(request.ctx, self.session_key, None))
        if session is None:
            self._clear_request_session(request)
            return
        try:
            await session.rollback()
        except Exception:
            logger.debug("Session rollback failed during lifecycle cleanup", exc_info=True)
        finally:
            try:
                await session.close()
            except Exception:
                logger.debug("Session close failed during lifecycle cleanup", exc_info=True)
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


@dataclass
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
        self.session_key = _make_unique_context_key(app, f"advanced_alchemy_sync_session_{self.session_key}")
        self.engine_key = _make_unique_context_key(app, f"advanced_alchemy_sync_engine_{self.engine_key}")
        self.session_maker_key = _make_unique_context_key(
            app, f"advanced_alchemy_sync_session_maker_{self.session_maker_key}"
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
                original_streaming_fn = raw_response.streaming_fn
                if original_streaming_fn is not None:

                    async def wrapped_streaming_fn(stream_response: Any) -> None:
                        try:
                            await original_streaming_fn(stream_response)
                        finally:
                            await self._cleanup_request_session(request)

                    raw_response.streaming_fn = wrapped_streaming_fn
                return None
            session = cast("Optional[Session]", getattr(request.ctx, self.session_key, None))
            if session is not None:
                try:
                    await self.session_handler(session=session, request=request, response=response)
                except Exception as exc:  # noqa: BLE001
                    return cast(
                        "HTTPResponse",
                        self.app.error_handler.response(request, exc),  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
                    )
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
        if self.engine_instance is None:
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
        loop = asyncio.get_event_loop()
        should_commit = (self.commit_mode == "autocommit" and 200 <= response.status < 300) or (  # noqa: PLR2004
            self.commit_mode == "autocommit_include_redirect" and 200 <= response.status < 400  # noqa: PLR2004
        )
        try:
            if should_commit:
                try:
                    await loop.run_in_executor(None, session.commit)
                except Exception:
                    logger.exception("Session commit failed during response handling")
                    try:
                        await loop.run_in_executor(None, session.rollback)
                    except Exception:
                        logger.debug("Session rollback failed after commit error", exc_info=True)
                    raise
            else:
                try:
                    await loop.run_in_executor(None, session.rollback)
                except Exception:
                    logger.debug("Session rollback failed during cleanup", exc_info=True)
        finally:
            try:
                await loop.run_in_executor(None, session.close)
            except Exception:
                logger.debug("Session close failed during cleanup", exc_info=True)
            self._clear_request_session(request)

    def _register_lifecycle_complete_signal(self, app: "Sanic[Any, Any]") -> None:
        registered_attr = f"_aa_complete_signal_{id(self)}"
        if getattr(app.ctx, registered_attr, False) is True:
            return
        setattr(app.ctx, registered_attr, True)

        @app.signal("http.lifecycle.complete")  # pyright: ignore[reportUnknownMemberType]
        async def on_complete(conn_info: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            await self._cleanup_request_from_conn_info(conn_info)

    async def _cleanup_request_session(self, request: "Request") -> None:
        session = cast("Optional[Session]", getattr(request.ctx, self.session_key, None))
        if session is None:
            self._clear_request_session(request)
            return
        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(None, session.rollback)
        except Exception:
            logger.debug("Session rollback failed during lifecycle cleanup", exc_info=True)
        finally:
            try:
                await loop.run_in_executor(None, session.close)
            except Exception:
                logger.debug("Session close failed during lifecycle cleanup", exc_info=True)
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

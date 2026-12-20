"""Configuration classes for Starlette integration.

This module provides configuration classes for integrating SQLAlchemy with Starlette applications,
including both synchronous and asynchronous database configurations.
"""

import contextlib
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Optional, Union, cast

from sqlalchemy.exc import OperationalError
from starlette.concurrency import run_in_threadpool  # pyright: ignore[reportUnknownVariableType]
from starlette.requests import Request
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
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session
    from starlette.applications import Starlette
    from starlette.middleware.base import RequestResponseEndpoint
    from starlette.responses import Response
    from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("advanced_alchemy.extensions.starlette")


def _echo(message: str) -> None:  # pragma: no cover
    """Echo a message using rich toolkit, click echo, or logger fallback."""
    try:
        from fastapi_cli.utils.cli import get_rich_toolkit
    except ImportError:
        try:
            from click import echo
        except ImportError:
            logger.info(message)
        else:
            echo(message)
    else:
        with get_rich_toolkit() as toolkit:
            toolkit.print(message, tag="INFO")


class SessionMiddleware:
    """Pure ASGI middleware for database session lifecycle management.

    Unlike BaseHTTPMiddleware, this intercepts the ``send`` callable directly to capture
    the response status code at the moment it is sent. This ensures ``response_status``
    is available on ``request.state`` before generator dependency cleanup runs, and avoids
    known Starlette issues with BaseHTTPMiddleware and generator dependencies.
    """

    __slots__ = (
        "_generator_managed_key",
        "_is_async",
        "_response_status_key",
        "_session_key",
        "app",
        "config",
    )

    def __init__(self, app: "ASGIApp", config: Union["SQLAlchemyAsyncConfig", "SQLAlchemySyncConfig"]) -> None:
        self.app = app
        self.config = config
        self._is_async = isinstance(config, SQLAlchemyAsyncConfig)
        self._session_key = config.session_key
        self._response_status_key = f"{config.session_key}_response_status"
        self._generator_managed_key = f"{config.session_key}_generator_managed"

    async def __call__(self, scope: "Scope", receive: "Receive", send: "Send") -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        reset_routing_context()

        status_code = 500
        response_started = False
        finalized = False

        async def send_wrapper(message: Any) -> None:
            nonlocal status_code, response_started, finalized
            if message["type"] == "http.response.start":
                status_code = message["status"]
                setattr(request.state, self._response_status_key, status_code)
                session = getattr(request.state, self._session_key, None)
                is_generator_managed = getattr(request.state, self._generator_managed_key, False)
                if session is not None and not is_generator_managed:
                    finalized = True
                    await self._handle_session_cleanup(session, request, status_code, close=False)
                response_started = True
            await send(message)

        exc_to_raise: Optional[BaseException] = None
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:  # noqa: BLE001
            exc_to_raise = exc
            if not response_started:
                setattr(request.state, self._response_status_key, 500)
        finally:
            session = getattr(request.state, self._session_key, None)
            is_generator_managed = getattr(request.state, self._generator_managed_key, False)
            if session is not None and not is_generator_managed:
                if finalized and not session.in_transaction():
                    await self._close_session(session, request)
                else:
                    cleanup_status = 500 if exc_to_raise is not None else status_code
                    await self._handle_session_cleanup(session, request, cleanup_status, close=True)

        if exc_to_raise is not None:
            raise exc_to_raise

    async def _close_session(self, session: Any, request: "Request") -> None:
        """Close an already-finalized session and clear its request-state attribute."""
        try:
            if self._is_async:
                await session.close()
            else:
                await run_in_threadpool(session.close)
        except Exception:
            logger.debug("Session close failed during cleanup", exc_info=True)
        finally:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(request.state, self._session_key)

    async def _handle_session_cleanup(
        self, session: Any, request: "Request", status_code: int, *, close: bool
    ) -> None:  # pragma: no cover
        """Clean up a non-generator-managed session before response headers are sent or on exit."""
        should_commit = should_commit_for_status(self.config.commit_mode, status_code)
        try:
            if self._is_async:
                await finalize_async_session(session, should_commit=should_commit, logger=logger, close=close)
            else:
                await finalize_sync_session_async(
                    session,
                    should_commit=should_commit,
                    logger=logger,
                    run_sync=run_in_threadpool,
                    close=close,
                )
        finally:
            if close:
                with contextlib.suppress(AttributeError, KeyError):
                    delattr(request.state, self._session_key)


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


@dataclass
class EngineConfig(_EngineConfig):
    """Configuration for SQLAlchemy's Engine.

    This class extends the base EngineConfig with Starlette-specific JSON serialization options.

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
    """SQLAlchemy Async config for Starlette."""

    app: "Optional[Starlette]" = None
    """The Starlette application instance."""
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

    def init_app(self, app: "Starlette") -> None:
        """Initialize the Starlette application with this configuration.

        Args:
            app: The Starlette application instance.
        """
        self.app = app
        self.bind_key = self.bind_key or "default"
        session_maker = self.create_session_maker()
        self.session_key = claim_unique_attr_key(app.state, f"advanced_alchemy_async_session_{self.session_key}")
        self.engine_key = claim_unique_attr_key(app.state, f"advanced_alchemy_async_engine_{self.engine_key}")
        self.session_maker_key = claim_unique_attr_key(
            app.state, f"advanced_alchemy_async_session_maker_{self.session_maker_key}"
        )
        setattr(app.state, self.engine_key, self.get_engine())
        setattr(app.state, self.session_maker_key, session_maker)

        app.add_middleware(SessionMiddleware, config=self)  # pyright: ignore[reportUnknownMemberType]

    async def on_startup(self) -> None:
        """Initialize the Starlette application with this configuration."""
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
        self, session: "AsyncSession", request: "Request", response: "Response"
    ) -> None:  # pragma: no cover
        """Handles the session after a request is processed.

        Applies the commit strategy and ensures the session is closed.

        Args:
            session: The database session.
            request: The incoming HTTP request.
            response: The outgoing HTTP response.
        """
        should_commit = should_commit_for_status(self.commit_mode, response.status_code)
        try:
            await finalize_async_session(session, should_commit=should_commit, logger=logger)
        finally:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(request.state, self.session_key)

    async def middleware_dispatch(
        self, request: "Request", call_next: "RequestResponseEndpoint"
    ) -> "Response":  # pragma: no cover
        """Middleware dispatch function to handle requests and responses.

        Processes the request, invokes the next middleware or route handler, and
        applies the session handler after the response is generated.

        For generator-managed sessions (e.g., from provide_service()), the middleware
        stores the response status but skips cleanup, allowing the generator to handle
        commit/rollback/close operations properly.

        Args:
            request: The incoming HTTP request.
            call_next: The next middleware or route handler.

        Returns:
            The HTTP response.
        """
        # Reset routing context for request-scoped isolation
        reset_routing_context()

        response = await call_next(request)

        # Store response status for generator dependencies to access during cleanup
        setattr(request.state, f"{self.session_key}_response_status", response.status_code)

        session = cast("Optional[AsyncSession]", getattr(request.state, self.session_key, None))

        # Check if session is managed by a generator dependency (e.g., provide_service)
        is_generator_managed = getattr(request.state, f"{self.session_key}_generator_managed", False)

        if session is not None and not is_generator_managed:
            # Only handle cleanup for non-generator-managed sessions
            await self.session_handler(session=session, request=request, response=response)

        return response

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
        if self.app is not None:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(self.app.state, self.engine_key)
                delattr(self.app.state, self.session_maker_key)
                delattr(self.app.state, self.session_key)


@dataclass(repr=False)
class SQLAlchemySyncConfig(_SQLAlchemySyncConfig):
    """SQLAlchemy Sync config for Starlette."""

    app: "Optional[Starlette]" = None
    """The Starlette application instance."""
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
        with self.engine_instance.begin() as conn:
            try:
                await run_in_threadpool(
                    lambda: metadata_registry.get(None if self.bind_key == "default" else self.bind_key).create_all(
                        conn
                    )
                )
            except OperationalError as exc:
                _echo(f" * Could not create target metadata. Reason: {exc}")

    def init_app(self, app: "Starlette") -> None:
        """Initialize the Starlette application with this configuration.

        Args:
            app: The Starlette application instance.
        """
        self.app = app
        self.bind_key = self.bind_key or "default"
        session_maker = self.create_session_maker()
        self.session_key = claim_unique_attr_key(app.state, f"advanced_alchemy_sync_session_{self.session_key}")
        self.engine_key = claim_unique_attr_key(app.state, f"advanced_alchemy_sync_engine_{self.engine_key}")
        self.session_maker_key = claim_unique_attr_key(
            app.state, f"advanced_alchemy_sync_session_maker_{self.session_maker_key}"
        )
        setattr(app.state, self.engine_key, self.get_engine())
        setattr(app.state, self.session_maker_key, session_maker)
        app.add_middleware(SessionMiddleware, config=self)  # pyright: ignore[reportUnknownMemberType]

    async def on_startup(self) -> None:
        """Initialize the Starlette application with this configuration."""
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
        self, session: "Session", request: "Request", response: "Response"
    ) -> None:  # pragma: no cover
        """Handles the session after a request is processed.

        Applies the commit strategy and ensures the session is closed.

        Args:
            session: The database session.
            request: The incoming HTTP request.
            response: The outgoing HTTP response.
        """
        should_commit = should_commit_for_status(self.commit_mode, response.status_code)
        try:
            await finalize_sync_session_async(
                session,
                should_commit=should_commit,
                logger=logger,
                run_sync=run_in_threadpool,
            )
        finally:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(request.state, self.session_key)

    async def middleware_dispatch(
        self, request: "Request", call_next: "RequestResponseEndpoint"
    ) -> "Response":  # pragma: no cover
        """Middleware dispatch function to handle requests and responses.

        Processes the request, invokes the next middleware or route handler, and
        applies the session handler after the response is generated.

        For generator-managed sessions (e.g., from provide_service()), the middleware
        stores the response status but skips cleanup, allowing the generator to handle
        commit/rollback/close operations properly.

        Args:
            request: The incoming HTTP request.
            call_next: The next middleware or route handler.

        Returns:
            The HTTP response.
        """
        # Reset routing context for request-scoped isolation
        reset_routing_context()

        response = await call_next(request)

        # Store response status for generator dependencies to access during cleanup
        setattr(request.state, f"{self.session_key}_response_status", response.status_code)

        session = cast("Optional[Session]", getattr(request.state, self.session_key, None))

        # Check if session is managed by a generator dependency (e.g., provide_service)
        is_generator_managed = getattr(request.state, f"{self.session_key}_generator_managed", False)

        if session is not None and not is_generator_managed:
            # Only handle cleanup for non-generator-managed sessions
            await self.session_handler(session=session, request=request, response=response)

        return response

    async def close_engine(self) -> None:  # pragma: no cover
        """Close the engines."""
        if self.engine_instance is not None:
            await run_in_threadpool(self.engine_instance.dispose)
        await run_in_threadpool(lambda: dispose_session_maker_sync(self.session_maker))

    async def on_shutdown(self) -> None:  # pragma: no cover
        """Handles the shutdown event by disposing of the SQLAlchemy engine.

        Ensures that all connections are properly closed during application shutdown.
        """
        await self.close_engine()
        if self.app is not None:
            with contextlib.suppress(AttributeError, KeyError):
                delattr(self.app.state, self.engine_key)
                delattr(self.app.state, self.session_maker_key)
                delattr(self.app.state, self.session_key)

"""Starlette integration for Google ADK persistence services."""

from typing import TYPE_CHECKING, Optional, cast

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import JSONResponse

from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.extensions.adk._exceptions import StaleSessionError
from advanced_alchemy.extensions.adk.artifacts import ADKAsyncArtifactService
from advanced_alchemy.extensions.adk.memory import ADKAsyncMemoryService
from advanced_alchemy.extensions.adk.plugins._config import ADKServiceConfig
from advanced_alchemy.extensions.adk.service import ADKAsyncSessionService

if TYPE_CHECKING:
    from starlette.applications import Starlette
    from starlette.types import ExceptionHandler

    from advanced_alchemy.extensions.starlette.extension import AdvancedAlchemy


async def stale_session_exception_handler(_: Request, exc: StaleSessionError) -> JSONResponse:
    """Convert ADK optimistic concurrency failures into HTTP 409 responses."""
    return JSONResponse(
        status_code=409,
        content={"error": "stale_session", "detail": str(exc)},
    )


class ADKStarletteExtension:
    """Starlette helper that lazily creates request-scoped ADK services."""

    def __init__(
        self,
        config: ADKServiceConfig,
        app: 'Optional["Starlette"]' = None,
        *,
        alchemy: 'Optional["AdvancedAlchemy"]' = None,
        bind_key: Optional[str] = None,
        session_state_key: Optional[str] = None,
    ) -> None:
        self.config = config
        self.alchemy = alchemy
        self.bind_key = bind_key
        self.session_state_key = session_state_key
        if app is not None:
            self.init_app(app)

    def init_app(self, app: "Starlette") -> None:
        """Register ADK helpers and exception handling on a Starlette application."""
        app.state.advanced_alchemy_adk = self
        app.add_exception_handler(StaleSessionError, cast("ExceptionHandler", stale_session_exception_handler))

    def get_adk_session_service(
        self,
        request: Request,
        bind_key: Optional[str] = None,
    ) -> ADKAsyncSessionService:
        """Return a request-cached async ADK session service."""
        resolved_key = bind_key if bind_key is not None else self.bind_key
        cache_key = self._cache_key(self.config.session_dependency_key, resolved_key)
        cached = getattr(request.state, cache_key, None)
        if isinstance(cached, ADKAsyncSessionService):
            return cached
        session = self._get_async_session(request, resolved_key)
        service = self.config.create_async_session_service(session)
        setattr(request.state, cache_key, service)
        return service

    def get_adk_artifact_service(
        self,
        request: Request,
        bind_key: Optional[str] = None,
    ) -> ADKAsyncArtifactService:
        """Return a request-cached async ADK artifact service."""
        resolved_key = bind_key if bind_key is not None else self.bind_key
        cache_key = self._cache_key(self.config.artifact_dependency_key, resolved_key)
        cached = getattr(request.state, cache_key, None)
        if isinstance(cached, ADKAsyncArtifactService):
            return cached
        session = self._get_async_session(request, resolved_key)
        service = self.config.create_async_artifact_service(session)
        setattr(request.state, cache_key, service)
        return service

    def get_adk_memory_service(
        self,
        request: Request,
        bind_key: Optional[str] = None,
    ) -> ADKAsyncMemoryService:
        """Return a request-cached async ADK memory service."""
        resolved_key = bind_key if bind_key is not None else self.bind_key
        cache_key = self._cache_key(self.config.memory_dependency_key, resolved_key)
        cached = getattr(request.state, cache_key, None)
        if isinstance(cached, ADKAsyncMemoryService):
            return cached
        session = self._get_async_session(request, resolved_key)
        service = self.config.create_async_memory_service(session)
        setattr(request.state, cache_key, service)
        return service

    def _get_async_session(self, request: Request, bind_key: Optional[str]) -> AsyncSession:
        if self.session_state_key is not None:
            session = getattr(request.state, self.session_state_key, None)
            if isinstance(session, AsyncSession):
                return session
        alchemy: Optional[AdvancedAlchemy] = self.alchemy or getattr(request.app.state, "advanced_alchemy", None)
        if alchemy is None:
            msg = "Advanced Alchemy Starlette extension must be registered or passed to ADKStarletteExtension."
            raise ImproperConfigurationError(msg)
        return alchemy.get_async_session(request, bind_key)

    @staticmethod
    def _cache_key(dependency_key: str, bind_key: Optional[str]) -> str:
        return f"{dependency_key}_{bind_key}" if bind_key is not None else dependency_key


def setup_adk(
    app: "Starlette",
    *,
    config: ADKServiceConfig,
    alchemy: 'Optional["AdvancedAlchemy"]' = None,
    bind_key: Optional[str] = None,
    session_state_key: Optional[str] = None,
) -> ADKStarletteExtension:
    """Register ADK helpers and exception handling on a Starlette app."""
    return ADKStarletteExtension(
        config=config,
        app=app,
        alchemy=alchemy,
        bind_key=bind_key,
        session_state_key=session_state_key,
    )


__all__ = ("ADKStarletteExtension", "setup_adk", "stale_session_exception_handler")

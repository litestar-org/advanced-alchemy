"""Sanic integration for Google ADK persistence services."""
# pyright: reportMissingTypeArgument=false, reportUnnecessaryIsInstance=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportUnusedFunction=false

from typing import TYPE_CHECKING, Optional, Union

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from advanced_alchemy.exceptions import ImproperConfigurationError, MissingDependencyError
from advanced_alchemy.extensions.adk._exceptions import StaleSessionError
from advanced_alchemy.extensions.adk.artifacts import ADKAsyncArtifactService
from advanced_alchemy.extensions.adk.memory import ADKAsyncMemoryService
from advanced_alchemy.extensions.adk.plugins._config import ADKServiceConfig
from advanced_alchemy.extensions.adk.service import ADKAsyncSessionService, ADKSyncSessionService

try:
    from sanic.response import json
    from sanic_ext import Extend
    from sanic_ext.extensions.base import Extension

    SANIC_INSTALLED = True
except ModuleNotFoundError:  # pragma: no cover
    SANIC_INSTALLED = False  # pyright: ignore[reportConstantRedefinition]
    Extension = object  # type: ignore
    Extend = object  # type: ignore
    json = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from sanic import Request, Sanic
    from sanic.response import HTTPResponse
    from sanic_ext import Extend as SanicExtend

    from advanced_alchemy.extensions.sanic.extension import AdvancedAlchemy


async def stale_session_exception_handler(_: "Request", exc: StaleSessionError) -> "HTTPResponse":
    """Convert ADK optimistic concurrency failures into HTTP 409 responses."""
    return json({"error": "stale_session", "detail": str(exc)}, status=409)  # type: ignore[misc]


class ADKSanicExtension(Extension):  # type: ignore[no-untyped-call, misc, valid-type]
    """Sanic extension that lazily exposes ADK services from Advanced Alchemy sessions."""

    name = "ADK"

    def __init__(
        self,
        *,
        config: ADKServiceConfig,
        sanic_app: Optional["Sanic"] = None,
        alchemy: 'Optional["AdvancedAlchemy"]' = None,
        bind_key: Optional[str] = None,
        session_context_key: Optional[str] = None,
    ) -> None:
        if not SANIC_INSTALLED:  # pragma: no cover
            msg = "Could not locate Sanic Extensions. Try: pip install sanic[ext]"
            raise MissingDependencyError(msg)
        self.adk_config = config
        self.alchemy = alchemy
        self.bind_key = bind_key
        self.session_context_key = session_context_key
        self._app = sanic_app
        if self._app is not None:
            self.register(self._app)

    @property
    def sanic_app(self) -> "Sanic":
        """Return the configured Sanic app."""
        if self._app is None:  # pragma: no cover
            msg = "ADKSanicExtension has not been initialized with a Sanic app."
            raise ImproperConfigurationError(msg)
        return self._app

    def register(self, sanic_app: "Sanic") -> None:
        """Register the extension with a Sanic app."""
        self._app = sanic_app
        Extend.register(self)  # pyright: ignore[reportUnknownMemberType,reportAttributeAccessIssue]

    def startup(self, bootstrap: "SanicExtend") -> None:  # pyright: ignore[reportUnknownParameterType,reportInvalidTypeForm]
        """Register ADK extension state and exception handling."""
        if bootstrap.app is not self.sanic_app:
            return
        app = self.sanic_app
        app.ctx.advanced_alchemy_adk = self
        app.exception(StaleSessionError)(stale_session_exception_handler)

    def get_adk_session_service(
        self,
        request: "Request",
        bind_key: Optional[str] = None,
    ) -> Union[ADKAsyncSessionService, ADKSyncSessionService]:
        """Return a request-cached ADK session service."""
        resolved_key = bind_key if bind_key is not None else self.bind_key
        cache_key = self._cache_key(self.adk_config.session_dependency_key, resolved_key)
        cached = getattr(request.ctx, cache_key, None)
        if isinstance(cached, (ADKAsyncSessionService, ADKSyncSessionService)):
            return cached
        session = self._get_session(request, resolved_key)
        service: Union[ADKAsyncSessionService, ADKSyncSessionService]
        if isinstance(session, AsyncSession):
            service = self.adk_config.create_async_session_service(session)
        elif isinstance(session, Session):
            service = self.adk_config.create_sync_session_service(session)
        else:  # pragma: no cover
            msg = f"Unsupported SQLAlchemy session type: {type(session).__name__}"
            raise ImproperConfigurationError(msg)
        setattr(request.ctx, cache_key, service)
        return service

    def get_adk_artifact_service(
        self,
        request: "Request",
        bind_key: Optional[str] = None,
    ) -> ADKAsyncArtifactService:
        """Return a request-cached ADK artifact service."""
        resolved_key = bind_key if bind_key is not None else self.bind_key
        cache_key = self._cache_key(self.adk_config.artifact_dependency_key, resolved_key)
        cached = getattr(request.ctx, cache_key, None)
        if isinstance(cached, ADKAsyncArtifactService):
            return cached
        session = self._get_session(request, resolved_key)
        if not isinstance(session, AsyncSession):
            msg = "ADK artifact service requires an async SQLAlchemy session."
            raise ImproperConfigurationError(msg)
        service = self.adk_config.create_async_artifact_service(session)
        setattr(request.ctx, cache_key, service)
        return service

    def get_adk_memory_service(
        self,
        request: "Request",
        bind_key: Optional[str] = None,
    ) -> ADKAsyncMemoryService:
        """Return a request-cached ADK memory service."""
        resolved_key = bind_key if bind_key is not None else self.bind_key
        cache_key = self._cache_key(self.adk_config.memory_dependency_key, resolved_key)
        cached = getattr(request.ctx, cache_key, None)
        if isinstance(cached, ADKAsyncMemoryService):
            return cached
        session = self._get_session(request, resolved_key)
        if not isinstance(session, AsyncSession):
            msg = "ADK memory service requires an async SQLAlchemy session."
            raise ImproperConfigurationError(msg)
        service = self.adk_config.create_async_memory_service(session)
        setattr(request.ctx, cache_key, service)
        return service

    def inject_services(self, request: "Request") -> None:
        """Attach configured ADK services to a Sanic request context."""
        session = self._get_session(request, self.bind_key)
        if isinstance(session, AsyncSession):
            setattr(
                request.ctx,
                self.adk_config.session_dependency_key,
                self.adk_config.create_async_session_service(session),
            )
            if self.adk_config.resolved_artifact_model is not None:
                setattr(
                    request.ctx,
                    self.adk_config.artifact_dependency_key,
                    self.adk_config.create_async_artifact_service(session),
                )
            if self.adk_config.memory_model is not None:
                setattr(
                    request.ctx,
                    self.adk_config.memory_dependency_key,
                    self.adk_config.create_async_memory_service(session),
                )
        elif isinstance(session, Session):
            setattr(
                request.ctx,
                self.adk_config.session_dependency_key,
                self.adk_config.create_sync_session_service(session),
            )
        else:  # pragma: no cover
            msg = f"Unsupported SQLAlchemy session type: {type(session).__name__}"
            raise ImproperConfigurationError(msg)

    def _get_session(self, request: "Request", bind_key: Optional[str]) -> Union[AsyncSession, Session]:
        if self.session_context_key is not None:
            session = getattr(request.ctx, self.session_context_key, None)
            if isinstance(session, (AsyncSession, Session)):
                return session
        alchemy: Optional[AdvancedAlchemy] = self.alchemy or getattr(request.app.ctx, "advanced_alchemy", None)
        if alchemy is None:
            msg = "Advanced Alchemy Sanic extension must be registered or passed to ADKSanicExtension."
            raise ImproperConfigurationError(msg)
        if hasattr(alchemy, "get_config"):
            config = alchemy.get_config(bind_key)
            existing = getattr(request.ctx, config.session_key, None)
            if isinstance(existing, (AsyncSession, Session)):
                return existing
            session = config.create_session_maker()()
            setattr(request.ctx, config.session_key, session)
            return session
        return alchemy.get_session(request, bind_key)

    @staticmethod
    def _cache_key(dependency_key: str, bind_key: Optional[str]) -> str:
        return f"{dependency_key}_{bind_key}" if bind_key is not None else dependency_key


__all__ = ("ADKSanicExtension", "stale_session_exception_handler")

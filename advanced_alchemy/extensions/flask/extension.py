"""Flask extension for Advanced Alchemy."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Callable, Optional, Union, cast

from flask import g
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.extensions.flask.cli import database_group
from advanced_alchemy.extensions.flask.config import SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from advanced_alchemy.routing.context import reset_routing_context
from advanced_alchemy.utils.cli_tools import add_command_with_aliases
from advanced_alchemy.utils.dependencies import resolve_manage_lifespan
from advanced_alchemy.utils.portals import Portal, PortalProvider

if TYPE_CHECKING:
    import click
    from flask import Flask


class AdvancedAlchemy:
    """Flask extension for Advanced Alchemy."""

    __slots__ = (
        "_config",
        "_has_async_config",
        "_session_makers",
        "portal_provider",
    )

    def __init__(
        self,
        config: "Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig, Sequence[Union[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig]]]",
        app: "Optional[Flask]" = None,
        *,
        portal_provider: "Optional[PortalProvider]" = None,
    ) -> None:
        """Initialize the extension.

        Args:
            config: One or more :class:`advanced_alchemy.extensions.flask.SQLAlchemySyncConfig` or
                :class:`advanced_alchemy.extensions.flask.SQLAlchemyAsyncConfig` instances.
            app: Optional Flask application instance.
            portal_provider: Optional portal provider for running async operations from sync contexts.
        """
        self.portal_provider = portal_provider if portal_provider is not None else PortalProvider()
        self._config = config if isinstance(config, Sequence) else [config]
        self._has_async_config = any(isinstance(c, SQLAlchemyAsyncConfig) for c in self.config)
        self._session_makers: dict[str, Callable[..., Union[AsyncSession, Session]]] = {}

        if app is not None:
            self.init_app(app)

    @property
    def portal(self) -> "Portal":
        """Get the portal."""
        return self.portal_provider.portal

    @property
    def config(self) -> "Sequence[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]":
        """Get the SQLAlchemy configuration(s).

        Returns:
            Sequence of :class:`advanced_alchemy.extensions.flask.SQLAlchemyAsyncConfig` or
            :class:`advanced_alchemy.extensions.flask.SQLAlchemySyncConfig` instances.
        """
        return self._config

    @property
    def is_async_enabled(self) -> bool:
        """Return True if any of the database configs are async."""
        return self._has_async_config

    def _is_async(self, bind_key: str) -> bool:
        """Check if the config for the given bind key is async.

        Args:
            bind_key: The bind key to check.

        Returns:
            True if the config is async, False otherwise.
        """
        config = next((c for c in self.config if (c.bind_key or "default") == bind_key), None)
        return isinstance(config, SQLAlchemyAsyncConfig)

    def init_app(self, app: "Flask") -> None:
        """Initialize the Flask application.

        Args:
            app: The Flask application to initialize.

        Raises:
            ImproperConfigurationError: If the extension is already registered on the Flask application.
        """
        if "advanced_alchemy" in app.extensions:
            msg = "Advanced Alchemy extension is already registered on this Flask application."
            raise ImproperConfigurationError(msg)

        has_managed_async = any(
            isinstance(cfg, SQLAlchemyAsyncConfig)
            and (
                not cfg.disable_di
                or resolve_manage_lifespan(disable_di=cfg.disable_di, manage_lifespan=cfg.manage_lifespan)
            )
            for cfg in self._config
        )
        if has_managed_async:
            self.portal_provider.start()

            for cfg in self._config:
                if isinstance(cfg, SQLAlchemyAsyncConfig) and resolve_manage_lifespan(
                    disable_di=cfg.disable_di, manage_lifespan=cfg.manage_lifespan
                ):
                    self.portal_provider.portal.call(cfg.create_all_metadata)

            @app.teardown_appcontext
            def shutdown_portal(_exception: "Optional[BaseException]" = None) -> None:  # pyright: ignore[reportUnusedFunction]
                """Stop the portal when the application shuts down."""
                if not app.debug:
                    with suppress(Exception):
                        self.portal_provider.stop()

        has_di_config = False
        for config in self.config:
            manages_lifespan = resolve_manage_lifespan(
                disable_di=config.disable_di, manage_lifespan=config.manage_lifespan
            )
            config.init_app(app, self.portal_provider.portal if has_managed_async else None)
            bind_key = config.bind_key if config.bind_key is not None else "default"
            if not config.disable_di:
                has_di_config = True
            if not config.disable_di or manages_lifespan:
                session_maker = config.create_session_maker()
                self._session_makers[bind_key] = session_maker

        if has_di_config:
            app.teardown_appcontext(self._teardown_appcontext)

        app.extensions["advanced_alchemy"] = self
        db_group_cmd = cast("click.Command", database_group)
        add_command_with_aliases(app.cli, db_group_cmd)

    def _teardown_appcontext(self, _exception: "Optional[BaseException]" = None) -> None:
        """Clean up resources when the application context ends."""
        for key in list(g):
            if key.startswith("advanced_alchemy_session_"):
                session = getattr(g, key)
                if isinstance(session, AsyncSession):
                    with suppress(ImproperConfigurationError):
                        self.portal_provider.portal.call(session.close)
                else:
                    session.close()
                delattr(g, key)

    def get_session(self, bind_key: str = "default") -> "Union[AsyncSession, Session]":
        """Get a new session from the configured session factory.

        Args:
            bind_key: The bind key to use for the session.

        Returns:
            A new session from the configured session factory.

        Raises:
            ImproperConfigurationError: If no session maker is found for the bind key.
        """
        if bind_key == "default" and len(self.config) == 1:
            bind_key = self.config[0].bind_key if self.config[0].bind_key is not None else "default"

        session_key = f"advanced_alchemy_session_{bind_key}"
        if hasattr(g, session_key):
            return cast("Union[AsyncSession, Session]", getattr(g, session_key))

        reset_routing_context()

        session_maker = self._session_makers.get(bind_key)
        if session_maker is None:
            msg = f'No session maker found for bind key "{bind_key}"'
            raise ImproperConfigurationError(msg)

        session = session_maker()

        if self._has_async_config:
            if not self.portal_provider.is_running:
                self.portal_provider.start()
            setattr(session, "_session_portal", self.portal_provider.portal)
        setattr(g, session_key, session)
        return session

    def get_async_session(self, bind_key: str = "default") -> AsyncSession:
        """Get an async session from the configured session factory.

        Args:
            bind_key: The bind key to use for the session.

        Raises:
            ImproperConfigurationError: If the session is not an async session.

        Returns:
            An async session from the configured session factory.
        """
        session = self.get_session(bind_key)
        if not isinstance(session, AsyncSession):
            msg = f"Expected async session for bind key {bind_key}, but got {type(session)}"
            raise ImproperConfigurationError(msg)
        return session

    def get_sync_session(self, bind_key: str = "default") -> Session:
        """Get a sync session from the configured session factory.

        Args:
            bind_key: The bind key to use for the session.

        Raises:
            ImproperConfigurationError: If the session is not a sync session.

        Returns:
            A sync session from the configured session factory.
        """
        session = self.get_session(bind_key)
        if not isinstance(session, Session):
            msg = f"Expected sync session for bind key {bind_key}, but got {type(session)}"
            raise ImproperConfigurationError(msg)
        return session

    @contextmanager
    def with_session(  # pragma: no cover
        self, bind_key: str = "default"
    ) -> "Generator[Union[AsyncSession, Session], None, None]":
        """Provide a transactional scope around a series of operations.

        Args:
            bind_key: The bind key to use for the session.

        Yields:
            A session.
        """
        session = self.get_session(bind_key)
        try:
            yield session
        finally:
            if isinstance(session, AsyncSession):
                with suppress(ImproperConfigurationError):
                    self.portal_provider.portal.call(session.close)
            else:
                session.close()

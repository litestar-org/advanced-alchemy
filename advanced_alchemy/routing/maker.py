"""Session maker factories for read/write routing.

This module provides session maker classes that create routing-aware sessions
with properly configured primary and replica engines.
"""

from typing import Any, Callable, Optional

import sqlalchemy
import sqlalchemy.ext.asyncio
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import sessionmaker

from advanced_alchemy.config.routing import RoutingConfig, RoutingStrategy
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.routing.selectors import EngineSelector, RandomSelector, RoundRobinSelector
from advanced_alchemy.routing.session import RoutingAsyncSession, RoutingSyncSession
from advanced_alchemy.utils.deprecation import warn_deprecation

__all__ = (
    "RoutingAsyncSessionMaker",
    "RoutingSyncSessionMaker",
    "dispose_session_maker_async",
    "dispose_session_maker_sync",
)


class RoutingSyncSessionMaker:
    """Factory for creating sync routing sessions.

    This class creates :class:`RoutingSyncSession` instances with properly
    configured engines and routing selectors.

    Example:
        Creating a routing session maker::

            maker = RoutingSyncSessionMaker(
                routing_config=RoutingConfig(
                    engines={
                        "writer": ["postgresql://primary"],
                        "reader": ["postgresql://replica1"],
                    }
                ),
                engine_config={"pool_size": 10},
            )

            session = maker()
    """

    __slots__ = (
        "_default_engine",
        "_engine_config",
        "_engines",
        "_routing_config",
        "_selectors",
        "_session_config",
        "_session_maker",
    )

    def __init__(
        self,
        routing_config: RoutingConfig,
        engine_config: Optional[dict[str, Any]] = None,
        session_config: Optional[dict[str, Any]] = None,
        create_engine_callable: Optional[Callable[[str], Engine]] = None,
    ) -> None:
        """Initialize the session maker.

        Args:
            routing_config: Configuration for read/write routing.
            engine_config: Configuration options for engine creation.
            session_config: Configuration options for session creation.
            create_engine_callable: Callable to create engines. Defaults to :func:`sqlalchemy.create_engine`,
                resolved at call time.
        """
        self._routing_config = routing_config
        self._engine_config = engine_config or {}
        self._session_config = (session_config or {}).copy()
        session_maker_kwargs = self._session_config.copy()
        session_maker_kwargs.pop("bind", None)
        session_maker_kwargs.pop("binds", None)
        session_maker_kwargs.pop("class_", None)
        self._session_maker: sessionmaker[RoutingSyncSession] = sessionmaker(
            class_=RoutingSyncSession,
            **session_maker_kwargs,
        )

        self._engines: dict[str, list[Engine]] = {}
        self._selectors: dict[str, EngineSelector[Engine]] = {}
        engine_factory: Callable[[str], Engine] = (
            create_engine_callable if create_engine_callable is not None else sqlalchemy.create_engine
        )

        for group in routing_config.engines:
            engines_for_group: list[Engine] = []
            for config in routing_config.get_engine_configs(group):
                engine = self._create_engine(config.connection_string, engine_factory)
                engines_for_group.append(engine)

            if engines_for_group:
                self._engines[group] = engines_for_group
                self._selectors[group] = self._create_selector(
                    engines_for_group,
                    routing_config.routing_strategy,
                )

        default_group = routing_config.default_group
        if (
            default_group not in self._engines or not self._engines[default_group]
        ) and not routing_config.primary_connection_string:
            msg = (
                f"Default group '{default_group}' has no engines configured. "
                "Ensure 'engines' contains this group or 'primary_connection_string' is set."
            )
            raise ImproperConfigurationError(msg)

        self._default_engine = self._engines[default_group][0]

    def _create_engine(
        self,
        connection_string: str,
        create_engine_callable: Callable[[str], Engine],
    ) -> Engine:
        """Create an engine with the configured options.

        Args:
            connection_string: Database connection string.
            create_engine_callable: Callable to create the engine.

        Returns:
            The created engine.
        """
        try:
            return create_engine_callable(connection_string, **self._engine_config)
        except TypeError:
            config = self._engine_config.copy()
            config.pop("json_deserializer", None)
            config.pop("json_serializer", None)
            return create_engine_callable(connection_string, **config)

    def _create_selector(
        self,
        engines: list[Engine],
        strategy: RoutingStrategy,
    ) -> EngineSelector[Engine]:
        """Create an engine selector for the given strategy.

        Args:
            engines: List of engines.
            strategy: The routing strategy to use.

        Returns:
            The appropriate selector instance.
        """
        if strategy == RoutingStrategy.RANDOM:
            return RandomSelector(engines)
        return RoundRobinSelector(engines)

    def __call__(self) -> RoutingSyncSession:
        """Create a new routing session.

        Any ``bind`` passed in the session config is ignored because
        routing controls bind selection.

        Returns:
            A new :class:`RoutingSyncSession` instance.
        """
        session_config = self._session_config.copy()
        session_config.pop("bind", None)
        session_config.pop("class_", None)
        return self._session_maker(
            routing_config=self._routing_config,
            selectors=self._selectors,
            default_engine=self._default_engine,
            **session_config,
        )

    def configure(self, **kwargs: Any) -> None:
        """Update session configuration options in place.

        Args:
            **kwargs: Session configuration options to merge into the maker.
        """
        maker_kwargs = kwargs.copy()
        maker_kwargs.pop("class_", None)
        self._session_config.update(maker_kwargs)
        maker_kwargs = kwargs.copy()
        maker_kwargs.pop("bind", None)
        maker_kwargs.pop("binds", None)
        maker_kwargs.pop("class_", None)
        self._session_maker.configure(**maker_kwargs)

    @property
    def session_maker(self) -> sessionmaker[RoutingSyncSession]:
        """Get the underlying SQLAlchemy sync sessionmaker used for event registration.

        Returns:
            The underlying :class:`sqlalchemy.orm.sessionmaker` instance.
        """
        return self._session_maker

    @property
    def sync_session_maker(self) -> sessionmaker[RoutingSyncSession]:
        """Get the underlying SQLAlchemy sync sessionmaker used for event registration.

        .. deprecated:: 1.13.0
            Use :attr:`session_maker` instead.

        Returns:
            The underlying :class:`sqlalchemy.orm.sessionmaker` instance.
        """
        warn_deprecation(
            version="1.13.0",
            deprecated_name="RoutingSyncSessionMaker.sync_session_maker",
            kind="property",
            removal_in="2.0.0",
            alternative="session_maker",
            stacklevel=2,
        )
        return self._session_maker

    @property
    def primary_engine(self) -> Engine:
        """Get the primary (default) engine.

        Returns:
            The primary database engine.
        """
        return self._default_engine

    @property
    def replica_engines(self) -> list[Engine]:
        """Get the replica engines (from read_group).

        Returns:
            List of replica database engines.
        """
        return self._engines.get(self._routing_config.read_group, [])

    @property
    def engines(self) -> dict[str, list[Engine]]:
        """Get all configured engines grouped by routing group name."""
        return self._engines

    def close_all(self) -> None:
        """Close all engines and release connections.

        Call this when shutting down to properly release database connections.
        """
        for engine_list in self._engines.values():
            for engine in engine_list:
                engine.dispose()


class RoutingAsyncSessionMaker:
    """Factory for creating async routing sessions.

    This class creates :class:`RoutingAsyncSession` instances with properly
    configured async engines and routing selectors.

    Example:
        Creating an async routing session maker::

            maker = RoutingAsyncSessionMaker(
                routing_config=RoutingConfig(
                    engines={
                        "writer": ["postgresql+asyncpg://primary"],
                        "reader": ["postgresql+asyncpg://replica1"],
                    }
                ),
                engine_config={"pool_size": 10},
            )

            async with maker() as session:
                result = await session.execute(select(User))
    """

    __slots__ = (
        "_default_engine",
        "_engine_config",
        "_engines",
        "_routing_config",
        "_selectors",
        "_session_config",
    )

    def __init__(
        self,
        routing_config: RoutingConfig,
        engine_config: Optional[dict[str, Any]] = None,
        session_config: Optional[dict[str, Any]] = None,
        create_engine_callable: Optional[Callable[[str], AsyncEngine]] = None,
    ) -> None:
        """Initialize the async session maker.

        Args:
            routing_config: Configuration for read/write routing.
            engine_config: Configuration options for engine creation.
            session_config: Configuration options for session creation.
            create_engine_callable: Callable to create async engines. Defaults to
                :func:`sqlalchemy.ext.asyncio.create_async_engine`, resolved at call time.
        """
        self._routing_config = routing_config
        self._engine_config = engine_config or {}
        self._session_config = (session_config or {}).copy()
        self._session_config.pop("class_", None)

        self._engines: dict[str, list[AsyncEngine]] = {}
        self._selectors: dict[str, EngineSelector[AsyncEngine]] = {}
        engine_factory: Callable[[str], AsyncEngine] = (
            create_engine_callable if create_engine_callable is not None else sqlalchemy.ext.asyncio.create_async_engine
        )

        for group in routing_config.engines:
            engines_for_group: list[AsyncEngine] = []
            for config in routing_config.get_engine_configs(group):
                engine = self._create_engine(config.connection_string, engine_factory)
                engines_for_group.append(engine)

            if engines_for_group:
                self._engines[group] = engines_for_group
                self._selectors[group] = self._create_selector(
                    engines_for_group,
                    routing_config.routing_strategy,
                )

        default_group = routing_config.default_group
        if default_group not in self._engines or not self._engines[default_group]:
            msg = (
                f"Default group '{default_group}' has no engines configured. "
                "Ensure 'engines' contains this group or 'primary_connection_string' is set."
            )
            raise ImproperConfigurationError(msg)

        self._default_engine = self._engines[default_group][0]

    def _create_engine(
        self,
        connection_string: str,
        create_engine_callable: Callable[[str], AsyncEngine],
    ) -> AsyncEngine:
        """Create an async engine with the configured options.

        Args:
            connection_string: Database connection string.
            create_engine_callable: Callable to create the engine.

        Returns:
            The created async engine.
        """
        try:
            return create_engine_callable(connection_string, **self._engine_config)
        except TypeError:
            config = self._engine_config.copy()
            config.pop("json_deserializer", None)
            config.pop("json_serializer", None)
            return create_engine_callable(connection_string, **config)

    def _create_selector(
        self,
        engines: list[AsyncEngine],
        strategy: RoutingStrategy,
    ) -> EngineSelector[AsyncEngine]:
        """Create an engine selector for the given strategy.

        Args:
            engines: List of replica async engines.
            strategy: The routing strategy to use.

        Returns:
            The appropriate selector instance.
        """
        if strategy == RoutingStrategy.RANDOM:
            return RandomSelector(engines)
        return RoundRobinSelector(engines)

    def __call__(self) -> RoutingAsyncSession:
        """Create a new async routing session.

        Any ``bind`` passed in the session config is ignored because
        routing controls bind selection.

        Returns:
            A new :class:`RoutingAsyncSession` instance.
        """
        session_config = self._session_config.copy()
        session_config.pop("bind", None)
        session_config.pop("class_", None)
        return RoutingAsyncSession(
            routing_config=self._routing_config,
            selectors=self._selectors,
            default_engine=self._default_engine,
            **session_config,
        )

    def configure(self, **kwargs: Any) -> None:
        """Update session configuration options in place.

        Args:
            **kwargs: Session configuration options to merge into the maker.
        """
        maker_kwargs = kwargs.copy()
        maker_kwargs.pop("class_", None)
        self._session_config.update(maker_kwargs)

    @property
    def primary_engine(self) -> AsyncEngine:
        """Get the primary (default) async engine.

        Returns:
            The primary database async engine.
        """
        return self._default_engine

    @property
    def replica_engines(self) -> list[AsyncEngine]:
        """Get the replica async engines (from read_group).

        Returns:
            List of replica database async engines.
        """
        return self._engines.get(self._routing_config.read_group, [])

    @property
    def engines(self) -> dict[str, list[AsyncEngine]]:
        """Get all configured async engines grouped by routing group name."""
        return self._engines

    async def close_all(self) -> None:
        """Close all engines and release connections.

        Call this when shutting down to properly release database connections.
        """
        for engine_list in self._engines.values():
            for engine in engine_list:
                await engine.dispose()


def dispose_session_maker_sync(session_maker: Any) -> None:
    """Dispose all engines owned by a sync routing session maker.

    No-op for non-routing session makers; the framework is responsible for
    disposing ``engine_instance`` separately. Use during application shutdown
    to release connections held by routing pools (primary + replicas).

    Args:
        session_maker: A session maker instance (any type).
    """
    if isinstance(session_maker, RoutingSyncSessionMaker):
        session_maker.close_all()


async def dispose_session_maker_async(session_maker: Any) -> None:
    """Dispose all engines owned by an async routing session maker.

    No-op for non-routing session makers; the framework is responsible for
    disposing ``engine_instance`` separately. Use during application shutdown
    to release connections held by routing pools (primary + replicas).

    Args:
        session_maker: A session maker instance (any type).
    """
    if isinstance(session_maker, RoutingAsyncSessionMaker):
        await session_maker.close_all()

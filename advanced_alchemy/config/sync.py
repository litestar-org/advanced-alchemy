"""Sync SQLAlchemy configuration module."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

import sqlalchemy
from sqlalchemy import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from advanced_alchemy.config.common import GenericAlembicConfig, GenericSessionConfig, GenericSQLAlchemyConfig
from advanced_alchemy.exceptions import ImproperConfigurationError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from advanced_alchemy.config.routing import RoutingConfig


__all__ = (
    "AlembicSyncConfig",
    "SQLAlchemySyncConfig",
    "SyncSessionConfig",
)


def _create_engine(url: str, **kwargs: Any) -> Engine:
    """Create an engine with :func:`sqlalchemy.create_engine`, looked up at call time.

    Looking the factory up on each call, instead of binding it at import time, means a patch applied
    after import (e.g. ``SQLAlchemyInstrumentor().instrument()`` from OpenTelemetry) still takes effect.

    Args:
        url: Database connection string.
        **kwargs: Engine options passed through to :func:`sqlalchemy.create_engine`.

    Returns:
        The created engine.
    """
    return sqlalchemy.create_engine(url, **kwargs)


@dataclass
class SyncSessionConfig(GenericSessionConfig[Connection, Engine, Session]):
    """Configuration for synchronous SQLAlchemy sessions."""


@dataclass
class AlembicSyncConfig(GenericAlembicConfig):
    """Configuration for Alembic's synchronous migrations.

    For details see: https://alembic.sqlalchemy.org/en/latest/api/config.html
    """


@dataclass
class SQLAlchemySyncConfig(GenericSQLAlchemyConfig[Engine, Session, sessionmaker[Session]]):
    """Synchronous SQLAlchemy Configuration.

    Note:
        The alembic configuration options are documented in the Alembic documentation.

    Example:
        Basic sync configuration::

            config = SQLAlchemySyncConfig(
                connection_string="postgresql://user:pass@localhost/db",
            )

        Configuration with read/write routing::

            from advanced_alchemy.config.routing import RoutingConfig

            config = SQLAlchemySyncConfig(
                routing_config=RoutingConfig(
                    primary_connection_string="postgresql://user:pass@primary/db",
                    read_replicas=["postgresql://user:pass@replica/db"],
                ),
            )
    """

    create_engine_callable: "Callable[[str], Engine]" = _create_engine
    """Callable that creates an :class:`Engine <sqlalchemy.Engine>` instance or instance of its subclass.

    Defaults to :func:`sqlalchemy.create_engine`, resolved at call time.
    """
    session_config: SyncSessionConfig = field(default_factory=SyncSessionConfig)  # pyright: ignore[reportIncompatibleVariableOverride]
    """Configuration options for the :class:`sessionmaker<sqlalchemy.orm.sessionmaker>`."""
    session_maker_class: type[sessionmaker[Session]] = sessionmaker  # pyright: ignore[reportIncompatibleVariableOverride]
    """Sessionmaker class to use."""
    alembic_config: AlembicSyncConfig = field(default_factory=AlembicSyncConfig)
    """Configuration for the SQLAlchemy Alembic migrations.

    The configuration options are documented in the Alembic documentation.
    """
    routing_config: "RoutingConfig | None" = None
    """Optional read/write routing configuration.

    When provided, enables automatic routing of read operations to replicas
    and write operations to the primary database.

    .. note::
        When using ``routing_config``, do not set ``connection_string``.
        The primary connection is specified in the routing config.
    """
    encryption_key: "str | bytes | Callable[[], str | bytes] | None" = None
    """Optional default encryption key registered for :class:`~advanced_alchemy.types.EncryptedString`,
    :class:`~advanced_alchemy.types.EncryptedText`, and :class:`~advanced_alchemy.types.TOTPSecret` columns
    that omit an explicit ``key`` argument.
    """

    def __post_init__(self) -> None:
        if self.encryption_key is not None:
            from advanced_alchemy.types.encrypted_string import set_default_encryption_key

            set_default_encryption_key(self.encryption_key)
        if self.routing_config is not None and self.connection_string is not None:
            msg = "Provide either 'connection_string' or 'routing_config', not both"
            raise ImproperConfigurationError(msg)
        if self.routing_config is not None:
            self.connection_string = self.routing_config.primary_connection_string
            if self.connection_string is None:
                configs = self.routing_config.get_engine_configs(self.routing_config.default_group)
                if configs:
                    self.connection_string = configs[0].connection_string

        super().__post_init__()

    def __hash__(self) -> int:
        return super().__hash__()

    def __eq__(self, other: object) -> bool:
        return super().__eq__(other)

    def create_session_maker(self) -> "Callable[[], Session]":
        """Get a session maker.

        If routing is configured, returns a routing-aware session maker.
        Otherwise, returns a standard session maker.

        Returns:
            A callable that creates session instances.
        """
        if self.session_maker:
            return self.session_maker

        from sqlalchemy import event

        from advanced_alchemy._listeners import (
            SyncCacheListener,
            SyncFileObjectListener,
            touch_updated_timestamp,
        )
        from advanced_alchemy.routing import RoutingSyncSessionMaker

        if self.routing_config is not None:
            routing_maker: Callable[[], Session] = RoutingSyncSessionMaker(
                routing_config=self.routing_config,
                engine_config=self.engine_config_dict,
                session_config=self.session_config_dict,
                create_engine_callable=self.create_engine_callable,
            )
            self.session_maker = routing_maker
        else:
            self.session_maker = super().create_session_maker()

        event_target: sessionmaker[Any] | None = None
        if isinstance(self.session_maker, sessionmaker):
            event_target = cast(
                "sessionmaker[Session]",
                self.session_maker,  # pyright: ignore[reportUnknownMemberType]
            )
        elif isinstance(self.session_maker, RoutingSyncSessionMaker):
            event_target = self.session_maker.session_maker

        if event_target is not None:
            if self.enable_file_object_listener:
                event.listen(event_target, "before_flush", SyncFileObjectListener.before_flush)
                event.listen(event_target, "after_commit", SyncFileObjectListener.after_commit)
                event.listen(event_target, "after_rollback", SyncFileObjectListener.after_rollback)
            if self.enable_touch_updated_timestamp_listener:
                event.listen(event_target, "before_flush", touch_updated_timestamp)
            event.listen(event_target, "after_commit", SyncCacheListener.after_commit)
            event.listen(event_target, "after_rollback", SyncCacheListener.after_rollback)

        if self.session_maker is None:  # pyright: ignore
            msg = "Session maker was not initialized."  # type: ignore[unreachable]
            raise ImproperConfigurationError(msg)
        return cast("sessionmaker[Session]", self.session_maker)  # pyright: ignore[reportUnknownMemberType]

    @contextmanager
    def get_session(self) -> "Generator[Session, None, None]":
        """Get a session context manager.

        Yields:
            A context manager yielding an active SQLAlchemy :class:`~sqlalchemy.orm.Session`.

        Examples:
            Using the session context manager:

            >>> with config.get_session() as session:
            ...     session.execute(...)
        """
        session_maker = self.create_session_maker()
        with session_maker() as session:
            yield session

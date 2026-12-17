import copy
import functools
import inspect
import math
import os
import sys
from dataclasses import dataclass, field, fields, is_dataclass
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Generic, Literal, Optional, Union, cast

from typing_extensions import Self, TypeVar

from advanced_alchemy.base import metadata_registry
from advanced_alchemy.config.engine import EngineConfig
from advanced_alchemy.config.routing import redact_connection_string
from advanced_alchemy.exceptions import ImproperConfigurationError, MissingDependencyError
from advanced_alchemy.utils.dataclass import Empty, simple_asdict

if TYPE_CHECKING:
    from datetime import timedelta

    from sqlalchemy import Connection, Engine, MetaData
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker
    from sqlalchemy.orm import Mapper, Query, Session, sessionmaker
    from sqlalchemy.orm.session import JoinTransactionMode
    from sqlalchemy.sql import TableClause

    from advanced_alchemy.cache import CacheConfig, CacheManager
    from advanced_alchemy.utils.dataclass import EmptyType

__all__ = (
    "ALEMBIC_TEMPLATE_PATH",
    "ConnectionT",
    "EngineT",
    "GenericAlembicConfig",
    "GenericSQLAlchemyConfig",
    "GenericSessionConfig",
    "SessionMakerT",
    "SessionT",
)


ALEMBIC_TEMPLATE_PATH = f"{Path(__file__).parent.parent}/alembic/templates"
"""Path to the Alembic templates."""
ConnectionT = TypeVar("ConnectionT", bound="Union[Connection, AsyncConnection]")
"""Type variable for SQLAlchemy connection types.

.. seealso::
    :class:`sqlalchemy.engine.Connection`
    :class:`sqlalchemy.ext.asyncio.AsyncConnection`
"""
EngineT = TypeVar("EngineT", bound="Union[Engine, AsyncEngine]")
"""Type variable for a SQLAlchemy engine.

.. seealso::
    :class:`sqlalchemy.engine.Engine`
    :class:`sqlalchemy.ext.asyncio.AsyncEngine`
"""
SessionT = TypeVar("SessionT", bound="Union[Session, AsyncSession]")
"""Type variable for a SQLAlchemy session.

.. seealso::
    :class:`sqlalchemy.orm.Session`
    :class:`sqlalchemy.ext.asyncio.AsyncSession`
"""
SessionMakerT = TypeVar("SessionMakerT", bound="Union[sessionmaker[Session], async_sessionmaker[AsyncSession]]")
"""Type variable for a SQLAlchemy sessionmaker.

.. seealso::
    :class:`sqlalchemy.orm.sessionmaker`
    :class:`sqlalchemy.ext.asyncio.async_sessionmaker`
"""


if sys.version_info >= (3, 10):
    _ConfigMeta = type
else:
    from abc import ABCMeta

    class _ConfigMeta(ABCMeta):
        """Keep new options keyword-only in inherited dataclass constructors on Python 3.9."""

        def __setattr__(cls, name: str, value: Any) -> None:
            if name == "__init__" and callable(value):
                value = cls._keyword_only_init(value)
            super().__setattr__(name, value)

        def _keyword_only_init(cls, init: Callable[..., Any]) -> Callable[..., Any]:
            if not is_dataclass(cls):
                return init
            names = {f.name for f in fields(cls) if f.metadata.get("kw_only")}
            original = inspect.signature(init)
            params = original.parameters.values()
            positional = [p for p in params if p.name not in names]
            keywords = [p.replace(kind=inspect.Parameter.KEYWORD_ONLY) for p in params if p.name in names]
            if not keywords:
                return init
            signature = original.replace(parameters=[*positional, *keywords])

            @functools.wraps(init)
            def initialize(*args: Any, **kwargs: Any) -> None:
                init(**signature.bind(*args, **kwargs).arguments)

            setattr(initialize, "__signature__", signature)
            return initialize


@dataclass
class GenericSessionConfig(Generic[ConnectionT, EngineT, SessionT], metaclass=_ConfigMeta):
    """SQLAlchemy async session config.

    Types:
        ConnectionT: :class:`sqlalchemy.engine.Connection` | :class:`sqlalchemy.ext.asyncio.AsyncConnection`
        EngineT: :class:`sqlalchemy.engine.Engine` | :class:`sqlalchemy.ext.asyncio.AsyncEngine`
        SessionT: :class:`sqlalchemy.orm.Session` | :class:`sqlalchemy.ext.asyncio.AsyncSession`
    """

    autobegin: "Union[bool, EmptyType]" = Empty
    """Automatically start transactions when database access is requested by an operation.

    Bool or :class:`Empty <advanced_alchemy.utils.dataclass.Empty>`
    """
    autoflush: "Union[bool, EmptyType]" = Empty
    """When ``True``, all query operations will issue a flush call to this :class:`Session <sqlalchemy.orm.Session>`
    before proceeding"""
    bind: "Optional[Union[EngineT, ConnectionT, EmptyType]]" = Empty
    """The :class:`Engine <sqlalchemy.engine.Engine>` or :class:`Connection <sqlalchemy.engine.Connection>` that new
    :class:`Session <sqlalchemy.orm.Session>` objects will be bound to."""
    binds: "Optional[Union[dict[Union[type[Any], Mapper[Any], TableClause, str], Union[EngineT, ConnectionT]], EmptyType]]" = Empty
    """A dictionary which may specify any number of :class:`Engine <sqlalchemy.engine.Engine>` or :class:`Connection
    <sqlalchemy.engine.Connection>` objects as the source of connectivity for SQL operations on a per-entity basis. The
    keys of the dictionary consist of any series of mapped classes, arbitrary Python classes that are bases for mapped
    classes, :class:`Table <sqlalchemy.schema.Table>` objects and :class:`Mapper <sqlalchemy.orm.Mapper>` objects. The
    values of the dictionary are then instances of :class:`Engine <sqlalchemy.engine.Engine>` or less commonly
    :class:`Connection <sqlalchemy.engine.Connection>` objects."""
    class_: "Union[type[SessionT], EmptyType]" = Empty
    """Class to use in order to create new :class:`Session <sqlalchemy.orm.Session>` objects."""
    expire_on_commit: "Union[bool, EmptyType]" = Empty
    """If ``True``, all instances will be expired after each commit."""
    info: "Optional[Union[dict[str, Any], EmptyType]]" = Empty
    """Optional dictionary of information that will be available via the
    :attr:`Session.info <sqlalchemy.orm.Session.info>`"""
    join_transaction_mode: "Union[JoinTransactionMode, EmptyType]" = Empty
    """Describes the transactional behavior to take when a given bind is a Connection that has already begun a
    transaction outside the scope of this Session; in other words the
    :meth:`sqlalchemy.engine.Connection.in_transaction` method returns True."""
    query_cls: "Optional[Union[type[Query], EmptyType]]" = Empty  # pyright: ignore[reportMissingTypeArgument]
    """Class which should be used to create new Query objects, as returned by the
    :attr:`Session.query() <sqlalchemy.orm.Session.query>` method."""
    twophase: "Union[bool, EmptyType]" = Empty
    """When ``True``, all transactions will be started as a "two phase" transaction, i.e. using the "two phase"
    semantics of the database in use along with an XID. During a :attr:`commit() <sqlalchemy.orm.Session.commit>`, after
    :attr:`flush() <sqlalchemy.orm.Session.flush>` has been issued for all attached databases, the
    :attr:`TwoPhaseTransaction.prepare() <sqlalchemy.engine.TwoPhaseTransaction.prepare>` method on each database`s
    :class:`TwoPhaseTransaction <sqlalchemy.engine.TwoPhaseTransaction>` will be called. This allows each database to
    roll back the entire transaction, before each transaction is committed."""
    if sys.version_info >= (3, 10):
        close_resets_only: "Union[bool, EmptyType]" = field(default=Empty, kw_only=True)
        """When ``True``, :meth:`Session.close() <sqlalchemy.orm.Session.close>` resets session state so the session
        instance can be reused; when ``False``, closing prevents further transactions on that instance."""
    else:
        close_resets_only: "Union[bool, EmptyType]" = field(default=Empty, metadata={"kw_only": True})


@dataclass(repr=False)
class GenericSQLAlchemyConfig(Generic[EngineT, SessionT, SessionMakerT], metaclass=_ConfigMeta):
    """Common SQLAlchemy Configuration.

    Types:
        EngineT: :class:`sqlalchemy.engine.Engine` or :class:`sqlalchemy.ext.asyncio.AsyncEngine`
        SessionT: :class:`sqlalchemy.orm.Session` or :class:`sqlalchemy.ext.asyncio.AsyncSession`
        SessionMakerT: :class:`sqlalchemy.orm.sessionmaker` or :class:`sqlalchemy.ext.asyncio.async_sessionmaker`
    """

    create_engine_callable: "Callable[[str], EngineT]"
    """Callable that creates an :class:`AsyncEngine <sqlalchemy.ext.asyncio.AsyncEngine>` instance or instance of its
    subclass.
    """
    session_config: "GenericSessionConfig[Any, Any, Any]"
    """Configuration options for either the :class:`async_sessionmaker <sqlalchemy.ext.asyncio.async_sessionmaker>`
    or :class:`sessionmaker <sqlalchemy.orm.sessionmaker>`.
    """
    session_maker_class: "type[Union[sessionmaker[Session], async_sessionmaker[AsyncSession]]]"
    """Sessionmaker class to use.

    .. seealso::
        :class:`sqlalchemy.orm.sessionmaker`
        :class:`sqlalchemy.ext.asyncio.async_sessionmaker`
    """
    connection_string: "Optional[str]" = field(default=None, repr=False)
    """Database connection string in one of the formats supported by SQLAlchemy.

    Notes:
        - For async connections, the connection string must include the correct async prefix.
          e.g. ``'postgresql+asyncpg://...'`` instead of ``'postgresql://'``, and for sync connections its the opposite.

    """
    engine_config: "EngineConfig" = field(default_factory=EngineConfig)
    """Configuration for the SQLAlchemy engine.

    The configuration options are documented in the SQLAlchemy documentation.
    """
    session_maker: "Optional[Callable[[], SessionT]]" = None
    """Callable that returns a session.

    If provided, the plugin will use this rather than instantiate a sessionmaker.
    """
    engine_instance: "Optional[EngineT]" = None
    """Optional engine to use.

    If set, the plugin will use the provided instance rather than instantiate an engine.
    """
    create_all: bool = False
    """If true, all models are automatically created on engine creation."""

    metadata: "Optional[MetaData]" = None
    """Optional metadata to use.

      If set, the plugin will use the provided instance rather than the default metadata."""
    bind_key: "Optional[str]" = None
    """Bind key to register a metadata to a specific engine configuration."""
    enable_touch_updated_timestamp_listener: bool = True
    """Enable Created/Updated Timestamp event listener.

    This is a listener that will update ``created_at`` and ``updated_at`` columns on record modification.
    Disable if you plan to bring your own update mechanism for these columns"""
    enable_file_object_listener: bool = True
    """Enable FileObject listener.

    This is a listener that will automatically save and delete :class:`FileObject <advanced_alchemy.types.file_object.FileObject>` instances when they are saved or deleted.

    Disable if you plan to bring your own save/delete mechanism for these columns"""
    file_object_raise_on_error: bool = True
    """Control FileObject error handling behavior.

    - ``False``: Log warnings on file operation failures, don't raise exceptions
    - ``True`` (default): Raise exceptions on file operation failures
    """
    cache_config: "Optional[CacheConfig]" = None
    """Optional :class:`CacheConfig <advanced_alchemy.cache.CacheConfig>` for dogpile.cache integration.

    When set, a :class:`CacheManager <advanced_alchemy.cache.CacheManager>` is instantiated during
    ``__post_init__`` and stored in ``session_config.info["cache_manager"]``. Repositories
    created against sessions produced by this config will pick the manager up automatically.

    Requires the optional ``dogpile.cache`` dependency (``pip install advanced-alchemy[dogpile]``);
    without it the manager falls back to a no-op ``NullRegion``.

    .. seealso::
        :doc:`/usage/caching`
    """
    cache_manager: "Optional[CacheManager]" = None
    """Optional pre-built :class:`CacheManager <advanced_alchemy.cache.CacheManager>` instance.

    Takes precedence over :attr:`cache_config`. Useful when sharing a single cache manager across
    multiple configs.
    """
    if sys.version_info >= (3, 10):
        pagination_cursor_secret: "Union[str, bytes, None]" = field(default=None, repr=False, kw_only=True)
        """Key that signs cursor pagination tokens issued by Litestar and FastAPI filter dependencies.

        Applies to every filter dependency of the application that sets no secret of its own. When unset, the
        ``ADVANCED_ALCHEMY_PAGINATION_CURSOR_SECRET`` and ``SECRET_KEY`` environment variables are used.
        Configurations of one application must agree on the value. Excluded from ``repr(config)`` so secrets
        are never written to logs.

        .. seealso::
            :doc:`/usage/repositories/cursor_pagination`
        """
        pagination_cursor_ttl: "Union[float, timedelta, None]" = field(default=None, kw_only=True)
        """Lifetime of cursor pagination tokens in seconds or as a ``timedelta``. ``None`` issues tokens that do not expire."""
        pagination_cursor_encrypted: "Optional[bool]" = field(default=None, kw_only=True)
        """Encrypt cursor pagination tokens so clients cannot read the key values."""
        encryption_key: "Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]]" = field(
            default=None, repr=False, kw_only=True
        )
        """Optional engine-scoped encryption key for :class:`EncryptedString <advanced_alchemy.types.EncryptedString>`,
        :class:`EncryptedText <advanced_alchemy.types.EncryptedText>`, and
        :class:`TOTPSecret <advanced_alchemy.types.TOTPSecret>` columns.

        When provided, the key is associated with the SQLAlchemy engine(s) created or managed by this
        configuration so multiple configurations with different keys do not overwrite one another.
        Excluded from ``repr(config)`` so secrets are never written to logs.
        """
    else:
        pagination_cursor_secret: "Union[str, bytes, None]" = field(
            default=None, repr=False, metadata={"kw_only": True}
        )
        pagination_cursor_ttl: "Union[float, timedelta, None]" = field(default=None, metadata={"kw_only": True})
        pagination_cursor_encrypted: "Optional[bool]" = field(default=None, metadata={"kw_only": True})
        encryption_key: "Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]]" = field(
            default=None, repr=False, metadata={"kw_only": True}
        )
    _SESSION_SCOPE_KEY_REGISTRY: "ClassVar[set[str]]" = field(init=False, default=cast("set[str]", set()))
    """Internal counter for ensuring unique identification of session scope keys in the class."""
    _ENGINE_APP_STATE_KEY_REGISTRY: "ClassVar[set[str]]" = field(init=False, default=cast("set[str]", set()))
    """Internal counter for ensuring unique identification of engine app state keys in the class."""
    _SESSIONMAKER_APP_STATE_KEY_REGISTRY: "ClassVar[set[str]]" = field(init=False, default=cast("set[str]", set()))
    """Internal counter for ensuring unique identification of sessionmaker state keys in the class."""

    def __post_init__(self) -> None:
        if self.connection_string is not None and self.engine_instance is not None:
            msg = "Only one of 'connection_string' or 'engine_instance' can be provided."
            raise ImproperConfigurationError(msg)
        if self.metadata is None:
            self.metadata = metadata_registry.get(self.bind_key)
        else:
            metadata_registry.set(self.bind_key, self.metadata)

        self.session_config = copy.copy(self.session_config)
        configured_info = self.session_config.info
        session_info: dict[str, Any] = (
            {} if configured_info is Empty or configured_info is None else dict(configured_info)
        )
        session_info["file_object_raise_on_error"] = self.file_object_raise_on_error
        self.session_config.info = session_info

        if self.cache_manager is None and self.cache_config is not None:
            from advanced_alchemy.cache import CacheManager

            self.cache_manager = CacheManager(self.cache_config)
        if self.cache_manager is not None:
            session_info["cache_manager"] = self.cache_manager

        if self.encryption_key is not None and self.engine_instance is not None:
            self._register_engine_encryption_key(self.engine_instance)

    def __repr__(self) -> str:
        parts: list[str] = []
        for f in fields(self):
            if f.name == "connection_string":
                value = getattr(self, f.name)
                redacted = redact_connection_string(value) if isinstance(value, str) else value
                parts.append(f"{f.name}={redacted!r}")
                continue
            if not f.repr:
                continue
            parts.append(f"{f.name}={getattr(self, f.name)!r}")
        return f"{type(self).__name__}({', '.join(parts)})"

    def __hash__(self) -> int:  # pragma: no cover
        return hash(
            (
                self.__class__.__qualname__,
                self.connection_string,
                self.engine_config.__class__.__qualname__,
                self.bind_key,
                id(self.cache_manager) if self.cache_manager is not None else None,
            )
        )

    def __eq__(self, other: object) -> bool:
        return self.__hash__() == other.__hash__()

    @property
    def engine_config_dict(self) -> dict[str, Any]:
        """Return the engine configuration as a dict.

        Returns:
            A string keyed dict of config kwargs for the SQLAlchemy :func:`sqlalchemy.create_engine`
            function.
        """
        return simple_asdict(self.engine_config, exclude_empty=True)

    @property
    def session_config_dict(self) -> dict[str, Any]:
        """Return the session configuration as a dict.

        Returns:
            A string keyed dict of config kwargs for the SQLAlchemy :class:`sqlalchemy.orm.sessionmaker`
            class.
        """
        return simple_asdict(self.session_config, exclude_empty=True)

    def get_engine(self) -> EngineT:
        """Return an engine. If none exists yet, create one.

        Raises:
            ImproperConfigurationError: if neither `connection_string` nor `engine_instance` are provided.

        Returns:
            :class:`sqlalchemy.engine.Engine` or :class:`sqlalchemy.ext.asyncio.AsyncEngine` instance used by the plugin.
        """
        if self.engine_instance:
            self._register_engine_encryption_key(self.engine_instance)
            return self.engine_instance

        if self.connection_string is None:
            msg = "One of 'connection_string' or 'engine_instance' must be provided."
            raise ImproperConfigurationError(msg)

        engine_config = self.engine_config_dict
        try:
            self.engine_instance = self.create_engine_callable(self.connection_string, **engine_config)
        except TypeError:
            del engine_config["json_deserializer"]
            del engine_config["json_serializer"]
            self.engine_instance = self.create_engine_callable(self.connection_string, **engine_config)
        self._register_engine_encryption_key(self.engine_instance)
        return self.engine_instance

    def create_session_maker(self) -> "Callable[[], SessionT]":  # pragma: no cover
        """Get a session maker. If none exists yet, create one.

        Returns:
            :class:`sqlalchemy.orm.sessionmaker` or :class:`sqlalchemy.ext.asyncio.async_sessionmaker` factory used by the plugin.
        """
        if self.session_maker:
            return self.session_maker

        session_kws = self.session_config_dict
        if session_kws.get("bind") is None:
            session_kws["bind"] = self.get_engine()
        self.session_maker = cast("Callable[[], SessionT]", self.session_maker_class(**session_kws))
        return self.session_maker

    @classmethod
    def from_env(cls, **kwargs: Any) -> Self:
        """Build a configuration populated from ``ADVANCED_ALCHEMY_*`` environment variables.

        Explicit keyword arguments always take precedence over environment variables.
        ``ADVANCED_ALCHEMY_CONNECTION_STRING`` is ignored when ``connection_string``,
        ``engine_instance``, or ``routing_config`` is passed explicitly.

        Args:
            **kwargs: Explicit configuration arguments passed to ``cls(...)``.

        Returns:
            A configured instance of ``cls``.
        """
        resolved = cls._resolve_external_kwargs(kwargs, pyproject_section={}, include_env=True)
        return cls(**resolved)

    @classmethod
    def from_pyproject(
        cls,
        path: "Optional[Union[str, Path]]" = None,
        *,
        include_env: bool = True,
        **kwargs: Any,
    ) -> Self:
        """Build a configuration populated from ``pyproject.toml`` (and optionally env vars).

        Reads ``[tool.advanced-alchemy]`` (or ``[tool.advanced_alchemy]`` / ``[tool.alchemy]``)
        along with nested ``engine_config`` / ``engine`` and ``alembic_config`` / ``alembic``
        tables. Explicit keyword arguments take precedence over environment variables (when
        ``include_env=True``), which take precedence over ``pyproject.toml``.

        Args:
            path: Optional explicit path to a ``pyproject.toml`` file. When ``None``, walks
                upward from the current working directory until a ``pyproject.toml`` or
                ``.git`` boundary is found.
            include_env: Whether ``ADVANCED_ALCHEMY_*`` environment variables override values
                loaded from ``pyproject.toml``. Defaults to ``True``.
            **kwargs: Explicit configuration arguments passed to ``cls(...)``.

        Returns:
            A configured instance of ``cls``.
        """
        pyproject_section = _load_pyproject_tool_section(path)
        resolved = cls._resolve_external_kwargs(kwargs, pyproject_section=pyproject_section, include_env=include_env)
        return cls(**resolved)

    def _register_engine_encryption_key(self, engine: Any) -> None:
        if self.encryption_key is None or engine is None:
            return
        sync_engine = getattr(engine, "sync_engine", engine)
        dialect = getattr(sync_engine, "dialect", None)
        if dialect is not None:
            from advanced_alchemy.types.encrypted_string import register_dialect_encryption_key

            register_dialect_encryption_key(dialect, self.encryption_key)

    @classmethod
    def _resolve_external_kwargs(
        cls,
        kwargs: dict[str, Any],
        *,
        pyproject_section: dict[str, Any],
        include_env: bool,
    ) -> dict[str, Any]:
        resolved_kwargs = dict(kwargs)
        cls_fields = {f.name: f for f in fields(cls)}
        has_engine_instance = resolved_kwargs.get("engine_instance") is not None
        has_routing_config = resolved_kwargs.get("routing_config") is not None

        if "connection_string" not in resolved_kwargs and not has_engine_instance and not has_routing_config:
            connection_string = _resolve_external_value(
                env_var="ADVANCED_ALCHEMY_CONNECTION_STRING" if include_env else None,
                pyproject_data=pyproject_section,
                key="connection_string",
                parser=_parse_str_value,
            )
            if connection_string is not None:
                resolved_kwargs["connection_string"] = connection_string

        for field_name, env_var, parser in _CONFIG_FIELD_SPECS:
            if field_name in resolved_kwargs or field_name not in cls_fields:
                continue
            resolved = _resolve_external_value(
                env_var=env_var if include_env else None,
                pyproject_data=pyproject_section,
                key=field_name,
                parser=parser,
            )
            if resolved is not None:
                resolved_kwargs[field_name] = resolved

        engine_config = cls._build_external_engine_config(
            resolved_kwargs.get("engine_config"),
            cls_fields.get("engine_config"),
            pyproject_section=pyproject_section,
            include_env=include_env,
        )
        if engine_config is not None:
            resolved_kwargs["engine_config"] = engine_config

        alembic_field = cls_fields.get("alembic_config")
        if alembic_field is not None:
            alembic_config = cls._build_external_alembic_config(
                resolved_kwargs.get("alembic_config"),
                alembic_field,
                pyproject_section=pyproject_section,
                include_env=include_env,
            )
            if alembic_config is not None:
                resolved_kwargs["alembic_config"] = alembic_config

        return resolved_kwargs

    @classmethod
    def _build_external_engine_config(
        cls,
        provided: Optional[EngineConfig],
        field_def: Any,
        *,
        pyproject_section: dict[str, Any],
        include_env: bool,
    ) -> Optional[EngineConfig]:
        engine_section = _get_pyproject_subsection(pyproject_section, ("engine_config", "engine"))
        base_config: EngineConfig
        if provided is not None:
            base_config = provided
        elif field_def is not None and callable(field_def.default_factory):
            base_config = cast("EngineConfig", field_def.default_factory())
        else:
            base_config = EngineConfig()

        engine_updates: dict[str, Any] = {}
        for field_name, env_var, parser in _ENGINE_FIELD_SPECS:
            if getattr(base_config, field_name) is not Empty:
                continue
            resolved = _resolve_external_value(
                env_var=env_var if include_env else None,
                pyproject_data=engine_section,
                key=field_name,
                parser=parser,
            )
            if resolved is not None:
                engine_updates[field_name] = resolved
        if not engine_updates:
            return provided
        updated = copy.copy(base_config)
        for field_name, value in engine_updates.items():
            setattr(updated, field_name, value)
        return updated

    @classmethod
    def _build_external_alembic_config(
        cls,
        provided: Any,
        field_def: Any,
        *,
        pyproject_section: dict[str, Any],
        include_env: bool,
    ) -> Optional["GenericAlembicConfig"]:
        alembic_section = _get_pyproject_subsection(pyproject_section, ("alembic_config", "alembic"))
        base_config: Optional[GenericAlembicConfig]
        alembic_explicit: frozenset[str]
        if isinstance(provided, GenericAlembicConfig):
            base_config = provided
            alembic_explicit = getattr(base_config, "_explicit_fields", frozenset())
        elif provided is None and callable(field_def.default_factory):
            base_config = cast("GenericAlembicConfig", field_def.default_factory())
            alembic_explicit = frozenset()
        else:
            return None

        alembic_updates: dict[str, Any] = {}
        for field_name, env_var, parser in _ALEMBIC_FIELD_SPECS:
            if field_name in alembic_explicit:
                continue
            resolved = _resolve_external_value(
                env_var=env_var if include_env else None,
                pyproject_data=alembic_section,
                key=field_name,
                parser=parser,
            )
            if resolved is not None:
                alembic_updates[field_name] = resolved
        if not alembic_updates:
            return base_config if provided is not None else None
        alembic_copy = copy.copy(base_config)
        for field_name, value in alembic_updates.items():
            setattr(alembic_copy, field_name, value)
        return alembic_copy


@dataclass
class GenericAlembicConfig:
    """Configuration for Alembic's :class:`Config <alembic.config.Config>`.

    When loaded via :meth:`GenericSQLAlchemyConfig.from_env` or
    :meth:`GenericSQLAlchemyConfig.from_pyproject`, unset scalar fields are also
    populated from ``ADVANCED_ALCHEMY_ALEMBIC_*`` environment variables or
    ``[tool.advanced-alchemy.alembic_config]`` in ``pyproject.toml``, with explicit
    constructor arguments taking precedence. Plain constructor calls ignore ambient
    environment variables and ``pyproject.toml``.

    For details see: https://alembic.sqlalchemy.org/en/latest/api/config.html
    """

    script_config: str = "alembic.ini"
    """A path to the Alembic configuration file such as ``alembic.ini``.  If left unset, the default configuration
    will be used.
    """
    version_table_name: str = "alembic_versions"
    """Configure the name of the table used to hold the applied alembic revisions.
    Defaults to ``alembic_versions``.
    """
    version_table_schema: "Optional[str]" = None
    """Configure the schema to use for the alembic revisions revisions.
    If unset, it defaults to connection's default schema."""
    script_location: str = "migrations"
    """A path to save generated migrations."""
    toml_file: "Optional[str]" = None
    """A path to the Alembic pyproject.toml configuration file.
    If left unset, the default configuration will be used.
    """
    user_module_prefix: "Optional[str]" = "sa."
    """User module prefix."""
    render_as_batch: bool = True
    """Render as batch."""
    compare_type: bool = False
    """Compare type."""
    template_path: str = ALEMBIC_TEMPLATE_PATH
    """Template path."""

    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        instance = super().__new__(cls)
        if args or kwargs:
            explicit = (
                frozenset((*kwargs.keys(), *(tuple(f.name for f in fields(cls) if f.init)[: len(args)])))
                if args
                else frozenset(kwargs)
            )
            object.__setattr__(instance, "_explicit_fields", explicit)
        return instance


setattr(GenericAlembicConfig.__new__, "__wrapped__", GenericAlembicConfig.__init__)


_PYPROJECT_TOOL_SECTIONS: tuple[str, ...] = ("advanced-alchemy", "advanced_alchemy", "alchemy")
_TRUTHY_STRINGS: frozenset[str] = frozenset({"1", "true", "yes", "on"})
_FALSY_STRINGS: frozenset[str] = frozenset({"0", "false", "no", "off"})


def _find_pyproject_toml() -> Optional[Path]:
    """Walk upward from the current working directory to locate ``pyproject.toml``."""
    try:
        current = Path.cwd()
    except OSError:
        return None
    while True:
        try:
            pyproject = current / "pyproject.toml"
            if pyproject.exists():
                return pyproject
            if (current / ".git").exists():
                return None
        except OSError:
            return None
        if current == current.parent:
            return None
        current = current.parent


def _load_toml_file(pyproject_path: Path) -> dict[str, Any]:
    """Load TOML data from ``pyproject_path`` using ``tomllib`` or ``tomli``."""
    toml_mod = import_module("tomllib" if sys.version_info >= (3, 11) else "tomli")
    with pyproject_path.open("rb") as file_obj:
        return cast("dict[str, Any]", toml_mod.load(file_obj))


def _load_pyproject_tool_section(path: "Optional[Union[str, Path]]" = None) -> dict[str, Any]:
    """Load the ``[tool.advanced-alchemy]`` (or ``advanced_alchemy`` / ``alchemy``) table if present."""
    pyproject_path = Path(path) if path is not None else _find_pyproject_toml()
    if pyproject_path is None:
        return {}
    try:
        data = _load_toml_file(pyproject_path)
    except ImportError as exc:
        raise MissingDependencyError(package="tomli") from exc
    except Exception as exc:
        msg = f"Failed to parse {pyproject_path}: {exc}"
        raise ImproperConfigurationError(msg) from exc

    raw_tool = data.get("tool")
    if not isinstance(raw_tool, dict):
        return {}
    tool_table = cast("dict[str, Any]", raw_tool)
    for section_name in _PYPROJECT_TOOL_SECTIONS:
        section = tool_table.get(section_name)
        if section is not None:
            if not isinstance(section, dict):
                msg = f"[tool.{section_name}] in {pyproject_path} must be a TOML table."
                raise ImproperConfigurationError(msg)
            return cast("dict[str, Any]", section)
    return {}


def _get_pyproject_subsection(section: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    """Return a validated nested TOML table from ``section`` if present."""
    for name in names:
        subsection = section.get(name)
        if subsection is not None:
            if not isinstance(subsection, dict):
                msg = f"'{name}' in [tool.advanced-alchemy] must be a TOML table."
                raise ImproperConfigurationError(msg)
            return cast("dict[str, Any]", subsection)
    return {}


def _parse_str_value(value: Any, source: str) -> str:
    """Validate and return a string configuration value."""
    if not isinstance(value, str):
        msg = f"Invalid string value for {source}: expected str, got {type(value).__name__}."
        raise ImproperConfigurationError(msg)
    return value


def _parse_bool_value(value: Any, source: str) -> bool:
    """Parse a boolean configuration value from an environment variable or TOML value."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _TRUTHY_STRINGS:
            return True
        if normalized in _FALSY_STRINGS:
            return False
    msg = f"Invalid boolean value for {source}: {value!r}."
    raise ImproperConfigurationError(msg)


def _parse_numeric_value(value: Any, source: str, target_type: Union[type[int], type[float]], label: str) -> Any:
    """Parse an int or float configuration value while rejecting booleans and non-finite floats."""
    if isinstance(value, bool):
        msg = f"Invalid {label} value for {source}: {value!r}."
        raise ImproperConfigurationError(msg)
    parsed: Any
    if target_type is int and isinstance(value, int):
        parsed = value
    elif target_type is float and isinstance(value, (int, float)):
        parsed = float(value)
    elif isinstance(value, str):
        try:
            parsed = target_type(value.strip())
        except ValueError as exc:
            msg = f"Invalid {label} value for {source}: {value!r}."
            raise ImproperConfigurationError(msg) from exc
    else:
        msg = f"Invalid {label} value for {source}: {value!r}."
        raise ImproperConfigurationError(msg)
    if target_type is float and not math.isfinite(parsed):
        msg = f"Invalid {label} value for {source}: {value!r}."
        raise ImproperConfigurationError(msg)
    return parsed


def _parse_int_value(value: Any, source: str) -> int:
    """Parse an integer configuration value from an environment variable or TOML value."""
    return cast("int", _parse_numeric_value(value, source, int, "integer"))


def _parse_positive_float_value(value: Any, source: str) -> float:
    """Parse a finite positive float configuration value."""
    parsed = cast("float", _parse_numeric_value(value, source, float, "float"))
    if parsed <= 0:
        msg = f"Invalid float value for {source}: {value!r}. Expected a positive finite number."
        raise ImproperConfigurationError(msg)
    return parsed


def _parse_echo_value(value: Any, source: str) -> Union[bool, Literal["debug"]]:
    """Parse a SQLAlchemy ``echo`` or ``echo_pool`` flag (bool or ``'debug'``)."""
    if isinstance(value, str) and value.strip().lower() == "debug":
        return "debug"
    try:
        return _parse_bool_value(value, source)
    except ImproperConfigurationError as exc:
        msg = f"Invalid echo value for {source}: {value!r}. Expected a boolean or 'debug'."
        raise ImproperConfigurationError(msg) from exc


def _resolve_external_value(
    *,
    env_var: Optional[str],
    pyproject_data: dict[str, Any],
    key: str,
    parser: Callable[[Any, str], Any],
) -> Any:
    """Resolve a configuration value with priority: environment variable > ``pyproject.toml``."""
    if env_var is not None:
        env_raw = os.environ.get(env_var)
        if env_raw:
            return parser(env_raw, env_var)
    if key in pyproject_data:
        return parser(pyproject_data[key], f"pyproject.toml ({key})")
    return None


_CONFIG_FIELD_SPECS: tuple[tuple[str, str, Callable[[Any, str], Any]], ...] = (
    ("bind_key", "ADVANCED_ALCHEMY_BIND_KEY", _parse_str_value),
    ("create_all", "ADVANCED_ALCHEMY_CREATE_ALL", _parse_bool_value),
    (
        "enable_touch_updated_timestamp_listener",
        "ADVANCED_ALCHEMY_ENABLE_TOUCH_UPDATED_TIMESTAMP_LISTENER",
        _parse_bool_value,
    ),
    (
        "enable_file_object_listener",
        "ADVANCED_ALCHEMY_ENABLE_FILE_OBJECT_LISTENER",
        _parse_bool_value,
    ),
    (
        "file_object_raise_on_error",
        "ADVANCED_ALCHEMY_FILE_OBJECT_RAISE_ON_ERROR",
        _parse_bool_value,
    ),
    (
        "pagination_cursor_ttl",
        "ADVANCED_ALCHEMY_PAGINATION_CURSOR_TTL",
        _parse_positive_float_value,
    ),
    (
        "pagination_cursor_encrypted",
        "ADVANCED_ALCHEMY_PAGINATION_CURSOR_ENCRYPTED",
        _parse_bool_value,
    ),
)

_ENGINE_FIELD_SPECS: tuple[tuple[str, str, Callable[[Any, str], Any]], ...] = (
    ("echo", "ADVANCED_ALCHEMY_ECHO", _parse_echo_value),
    ("echo_pool", "ADVANCED_ALCHEMY_ECHO_POOL", _parse_echo_value),
    ("pool_size", "ADVANCED_ALCHEMY_POOL_SIZE", _parse_int_value),
    ("max_overflow", "ADVANCED_ALCHEMY_MAX_OVERFLOW", _parse_int_value),
    ("pool_timeout", "ADVANCED_ALCHEMY_POOL_TIMEOUT", _parse_int_value),
    ("pool_recycle", "ADVANCED_ALCHEMY_POOL_RECYCLE", _parse_int_value),
    ("pool_pre_ping", "ADVANCED_ALCHEMY_POOL_PRE_PING", _parse_bool_value),
    ("pool_use_lifo", "ADVANCED_ALCHEMY_POOL_USE_LIFO", _parse_bool_value),
    ("hide_parameters", "ADVANCED_ALCHEMY_HIDE_PARAMETERS", _parse_bool_value),
    ("isolation_level", "ADVANCED_ALCHEMY_ISOLATION_LEVEL", _parse_str_value),
    ("query_cache_size", "ADVANCED_ALCHEMY_QUERY_CACHE_SIZE", _parse_int_value),
    ("logging_name", "ADVANCED_ALCHEMY_LOGGING_NAME", _parse_str_value),
    ("pool_logging_name", "ADVANCED_ALCHEMY_POOL_LOGGING_NAME", _parse_str_value),
)

_ALEMBIC_FIELD_SPECS: tuple[tuple[str, str, Callable[[Any, str], Any]], ...] = (
    ("script_config", "ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_CONFIG", _parse_str_value),
    ("version_table_name", "ADVANCED_ALCHEMY_ALEMBIC_VERSION_TABLE_NAME", _parse_str_value),
    ("version_table_schema", "ADVANCED_ALCHEMY_ALEMBIC_VERSION_TABLE_SCHEMA", _parse_str_value),
    ("script_location", "ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_LOCATION", _parse_str_value),
    ("toml_file", "ADVANCED_ALCHEMY_ALEMBIC_TOML_FILE", _parse_str_value),
    ("user_module_prefix", "ADVANCED_ALCHEMY_ALEMBIC_USER_MODULE_PREFIX", _parse_str_value),
    ("render_as_batch", "ADVANCED_ALCHEMY_ALEMBIC_RENDER_AS_BATCH", _parse_bool_value),
    ("compare_type", "ADVANCED_ALCHEMY_ALEMBIC_COMPARE_TYPE", _parse_bool_value),
    ("template_path", "ADVANCED_ALCHEMY_ALEMBIC_TEMPLATE_PATH", _parse_str_value),
)

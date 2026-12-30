"""Unit tests for SQLAlchemyAsyncConfig.create_session_maker and __post_init__."""

import inspect
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import Session, sessionmaker

from advanced_alchemy.config.asyncio import AsyncSessionConfig, SQLAlchemyAsyncConfig
from advanced_alchemy.config.common import GenericAlembicConfig, GenericSQLAlchemyConfig
from advanced_alchemy.config.routing import RoutingConfig
from advanced_alchemy.config.sync import SQLAlchemySyncConfig
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.extensions.flask import SQLAlchemyAsyncConfig as FlaskAsyncConfig
from advanced_alchemy.extensions.flask import SQLAlchemySyncConfig as FlaskSyncConfig
from advanced_alchemy.extensions.litestar import SQLAlchemyAsyncConfig as LitestarAsyncConfig
from advanced_alchemy.extensions.litestar import SQLAlchemySyncConfig as LitestarSyncConfig
from advanced_alchemy.extensions.sanic import SQLAlchemyAsyncConfig as SanicAsyncConfig
from advanced_alchemy.extensions.sanic import SQLAlchemySyncConfig as SanicSyncConfig
from advanced_alchemy.extensions.starlette import SQLAlchemyAsyncConfig as StarletteAsyncConfig
from advanced_alchemy.extensions.starlette import SQLAlchemySyncConfig as StarletteSyncConfig
from advanced_alchemy.utils.dataclass import Empty

requires_kw_only = pytest.mark.skipif(
    sys.version_info < (3, 10),
    reason="Options added in 1.13 are keyword-only from Python 3.10; Python 3.9 keeps them positional.",
)


def test_create_session_maker_returns_existing() -> None:
    """When session_maker is already set, return it without creating a new one."""
    existing_maker = MagicMock()
    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///")
    config.session_maker = existing_maker

    result = config.create_session_maker()
    assert result is existing_maker


def test_create_session_maker_standard_path() -> None:
    """Standard path creates a sessionmaker and registers all listeners."""
    mock_session_maker = MagicMock(spec=async_sessionmaker)

    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///")

    with (
        patch.object(
            GenericSQLAlchemyConfig,
            "create_session_maker",
            return_value=mock_session_maker,
        ),
        patch("sqlalchemy.event.listen") as mock_listen,
        patch("advanced_alchemy.config.asyncio.sync_sessionmaker") as mock_sync_maker_factory,
    ):
        mock_sync_maker = MagicMock()
        mock_sync_maker_factory.return_value = mock_sync_maker
        result = config.create_session_maker()

    assert result is mock_session_maker
    # Should register: before_flush, after_commit, after_rollback for file object
    #                  before_flush for timestamp
    #                  after_commit, after_rollback for cache
    assert mock_listen.call_count == 6

    # Verify session_maker.configure was called with the sync_maker
    mock_session_maker.configure.assert_called_once_with(sync_session_class=mock_sync_maker)

    # Verify listeners are attached to the sync_maker, not the async session_maker
    for call in mock_listen.call_args_list:
        assert call.args[0] is mock_sync_maker
        assert call.args[0] is not mock_session_maker

    # Verify file object listeners
    listener_events = [c.args[1] for c in mock_listen.call_args_list]
    assert "before_flush" in listener_events
    assert "after_commit" in listener_events
    assert "after_rollback" in listener_events


def test_create_session_maker_file_object_listener_disabled() -> None:
    """Skips file object listener registration when disabled."""
    mock_session_maker = MagicMock(spec=async_sessionmaker)

    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///",
        enable_file_object_listener=False,
    )

    with (
        patch.object(
            GenericSQLAlchemyConfig,
            "create_session_maker",
            return_value=mock_session_maker,
        ),
        patch("sqlalchemy.event.listen") as mock_listen,
    ):
        config.create_session_maker()

    # Without file object listener: timestamp (1) + cache (2) = 3
    assert mock_listen.call_count == 3


def test_create_session_maker_timestamp_listener_disabled() -> None:
    """Skips timestamp listener when disabled."""
    mock_session_maker = MagicMock(spec=async_sessionmaker)

    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///",
        enable_touch_updated_timestamp_listener=False,
    )

    with (
        patch.object(
            GenericSQLAlchemyConfig,
            "create_session_maker",
            return_value=mock_session_maker,
        ),
        patch("sqlalchemy.event.listen") as mock_listen,
    ):
        config.create_session_maker()

    # Without timestamp: file object (3) + cache (2) = 5
    assert mock_listen.call_count == 5


def test_post_init_routing_and_connection_string_conflict() -> None:
    """Raises ImproperConfigurationError when both routing_config and connection_string are set."""
    mock_routing = MagicMock()
    mock_routing.primary_connection_string = "sqlite+aiosqlite:///"

    with pytest.raises(ImproperConfigurationError, match="Provide either"):
        SQLAlchemyAsyncConfig(
            connection_string="sqlite+aiosqlite:///",
            routing_config=mock_routing,
        )


def test_post_init_routing_config_sets_connection_string() -> None:
    """Routing config populates connection_string from primary."""
    mock_routing = MagicMock()
    mock_routing.primary_connection_string = "sqlite+aiosqlite:///routed"
    mock_routing.get_engine_configs.return_value = []

    config = SQLAlchemyAsyncConfig(routing_config=mock_routing)
    assert config.connection_string == "sqlite+aiosqlite:///routed"


def test_post_init_routing_config_fallback_to_engine_configs() -> None:
    """Falls back to engine configs when primary_connection_string is None."""
    mock_engine_config = MagicMock()
    mock_engine_config.connection_string = "sqlite+aiosqlite:///fallback"

    mock_routing = MagicMock()
    mock_routing.primary_connection_string = None
    mock_routing.default_group = "default"
    mock_routing.get_engine_configs.return_value = [mock_engine_config]

    config = SQLAlchemyAsyncConfig(routing_config=mock_routing)
    assert config.connection_string == "sqlite+aiosqlite:///fallback"


def test_post_init_cache_config_builds_manager() -> None:
    """cache_config triggers CacheManager creation and propagation to session.info."""
    from advanced_alchemy.cache import CacheConfig, CacheManager

    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        cache_config=CacheConfig(backend="dogpile.cache.memory", expiration_time=300),
    )
    assert isinstance(config.cache_manager, CacheManager)
    info = config.session_config.info
    assert isinstance(info, dict)
    assert info["cache_manager"] is config.cache_manager


def test_post_init_cache_config_with_session_info_none_builds_manager() -> None:
    """cache_config propagates cache_manager when session_config.info is None."""
    from advanced_alchemy.cache import CacheConfig, CacheManager

    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=AsyncSessionConfig(info=None),
        cache_config=CacheConfig(backend="dogpile.cache.memory", expiration_time=300),
    )
    assert isinstance(config.cache_manager, CacheManager)
    info = config.session_config.info
    assert isinstance(info, dict)
    assert info["file_object_raise_on_error"] is True
    assert info["cache_manager"] is config.cache_manager


def test_post_init_explicit_cache_manager_overrides() -> None:
    """An explicit cache_manager is preserved and propagated; cache_config is not re-instantiated."""
    from advanced_alchemy.cache import CacheConfig, CacheManager

    manager = CacheManager(CacheConfig(backend="dogpile.cache.memory"))
    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        cache_manager=manager,
    )
    assert config.cache_manager is manager
    info = config.session_config.info
    assert isinstance(info, dict)
    assert info["cache_manager"] is manager


def test_post_init_without_cache_config_leaves_info_clean() -> None:
    """No cache_config means no cache_manager key on session.info."""
    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    assert config.cache_manager is None
    info = config.session_config.info
    assert isinstance(info, dict)
    assert "cache_manager" not in info


def test_post_init_does_not_alias_shared_session_config_info() -> None:
    """Two configs sharing a session_config must not clobber each other's cache_manager."""
    from advanced_alchemy.cache import CacheConfig, CacheManager
    from advanced_alchemy.config.asyncio import AsyncSessionConfig

    shared = AsyncSessionConfig(info={"user_key": "preserved"})
    mgr_a = CacheManager(CacheConfig(backend="dogpile.cache.memory", key_prefix="a:"))
    mgr_b = CacheManager(CacheConfig(backend="dogpile.cache.memory", key_prefix="b:"))

    cfg_a = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=shared,
        cache_manager=mgr_a,
    )
    cfg_b = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=shared,
        cache_manager=mgr_b,
    )

    info_a = cfg_a.session_config.info
    info_b = cfg_b.session_config.info
    assert isinstance(info_a, dict)
    assert isinstance(info_b, dict)
    assert info_a["cache_manager"] is mgr_a
    assert info_b["cache_manager"] is mgr_b
    # User-supplied keys survive the defensive copy.
    assert info_a["user_key"] == "preserved"
    assert info_b["user_key"] == "preserved"


def test_hash_distinguishes_configs_by_cache_manager() -> None:
    """Configs identical except for cache_manager hash differently."""
    from advanced_alchemy.cache import CacheConfig, CacheManager

    mgr_a = CacheManager(CacheConfig(backend="dogpile.cache.memory", key_prefix="a:"))
    mgr_b = CacheManager(CacheConfig(backend="dogpile.cache.memory", key_prefix="b:"))

    cfg_a = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:", cache_manager=mgr_a)
    cfg_b = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:", cache_manager=mgr_b)
    cfg_none = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")

    assert hash(cfg_a) != hash(cfg_b)
    assert hash(cfg_a) != hash(cfg_none)


def test_get_engine_uses_create_async_engine_patched_after_config_creation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default engine factory is resolved when the engine is created, so later patches (e.g. OpenTelemetry) apply."""
    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    patched_engine = MagicMock()
    patched_create_engine = MagicMock(return_value=patched_engine)
    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", patched_create_engine)

    assert config.get_engine() is patched_engine
    patched_create_engine.assert_called_once_with("sqlite+aiosqlite:///:memory:", **config.engine_config_dict)


def test_create_session_maker_forwards_create_engine_callable_to_routing() -> None:
    """Custom create_engine_callable on a routed async config is forwarded to RoutingAsyncSessionMaker."""
    custom_factory = MagicMock(return_value=MagicMock(spec=["dispose", "sync_engine"]))
    config = SQLAlchemyAsyncConfig(
        routing_config=RoutingConfig(
            primary_connection_string="sqlite+aiosqlite:///:memory:",
            read_replicas=["sqlite+aiosqlite:///:memory:"],
        ),
        create_engine_callable=custom_factory,
    )

    config.create_session_maker()

    assert custom_factory.call_count == 2


@pytest.mark.asyncio
async def test_get_engine_uses_default_sqlalchemy_async_factory_without_patch() -> None:
    """Without an active instrumentation patch, async engine creation falls through to SQLAlchemy's default factory."""
    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    engine = config.get_engine()
    try:
        assert engine.url.drivername == "sqlite+aiosqlite"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_session_maker_preserves_custom_sync_session_subclass() -> None:
    """Caller sync_session_class Session subclasses are preserved and receive configured listeners."""

    class CustomSyncSession(Session):
        pass

    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=AsyncSessionConfig(sync_session_class=CustomSyncSession),
    )
    engine = config.get_engine()
    try:
        async with config.get_session() as session:
            assert isinstance(session.sync_session, CustomSyncSession)
            assert session.sync_session.dispatch.before_flush
            assert session.sync_session.dispatch.after_commit
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_session_maker_preserves_custom_sync_sessionmaker() -> None:
    """Caller sync_sessionmaker instances are preserved without mutating shared makers."""
    from sqlalchemy import event

    from advanced_alchemy._listeners import AsyncCacheListener, AsyncFileObjectListener, touch_updated_timestamp

    class CustomSyncSession(Session):
        pass

    custom_maker = sessionmaker(class_=CustomSyncSession)
    config_enabled = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=AsyncSessionConfig(sync_session_class=custom_maker),
    )
    config_disabled = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=AsyncSessionConfig(sync_session_class=custom_maker),
        enable_file_object_listener=False,
        enable_touch_updated_timestamp_listener=False,
    )
    engine_enabled = config_enabled.get_engine()
    engine_disabled = config_disabled.get_engine()
    try:
        async with config_enabled.get_session() as session:
            assert isinstance(session.sync_session, CustomSyncSession)
            assert config_enabled.session_config.sync_session_class is custom_maker
            assert event.contains(session.sync_session, "before_flush", AsyncFileObjectListener.before_flush)
            assert event.contains(session.sync_session, "before_flush", touch_updated_timestamp)
            assert event.contains(session.sync_session, "after_commit", AsyncCacheListener.after_commit)
            assert event.contains(session.sync_session, "after_rollback", AsyncCacheListener.after_rollback)

        async with config_disabled.get_session() as session_disabled:
            assert not event.contains(
                session_disabled.sync_session, "before_flush", AsyncFileObjectListener.before_flush
            )
            assert not event.contains(session_disabled.sync_session, "before_flush", touch_updated_timestamp)
            assert event.contains(session_disabled.sync_session, "after_commit", AsyncCacheListener.after_commit)

        assert callable(custom_maker)
        with custom_maker() as plain_session:
            assert touch_updated_timestamp not in plain_session.dispatch.before_flush
    finally:
        await engine_enabled.dispose()
        await engine_disabled.dispose()


@pytest.mark.asyncio
async def test_create_session_maker_wraps_plain_sync_factory_callable() -> None:
    """Plain callable sync_session_class factories receive listeners on created sessions."""
    from typing import Any

    class CustomSyncSession(Session):
        pass

    def custom_factory(**kwargs: Any) -> CustomSyncSession:
        return CustomSyncSession(**kwargs)

    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        session_config=AsyncSessionConfig(sync_session_class=custom_factory),
    )
    engine = config.get_engine()
    try:
        async with config.get_session() as session:
            assert isinstance(session.sync_session, CustomSyncSession)
            assert config.session_config.sync_session_class is custom_factory
            assert session.sync_session.dispatch.before_flush
            assert session.sync_session.dispatch.after_commit
    finally:
        await engine.dispose()


def test_async_session_config_propagates_close_resets_only() -> None:
    config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite://",
        session_config=AsyncSessionConfig(close_resets_only=True),
    )
    assert config.session_config_dict["close_resets_only"] is True


@requires_kw_only
def test_async_session_config_preserves_positional_session_class() -> None:
    args: tuple[Any, ...] = (Empty,) * 10 + (Session,)
    session_config = AsyncSessionConfig(*args, close_resets_only=True)
    assert session_config.sync_session_class is Session
    assert session_config.close_resets_only is True


@requires_kw_only
@pytest.mark.parametrize(
    ("config_cls", "first_extension_field"),
    [
        (SQLAlchemyAsyncConfig, None),
        (SQLAlchemySyncConfig, None),
        (LitestarAsyncConfig, "before_send_handler"),
        (LitestarSyncConfig, "before_send_handler"),
        (FlaskAsyncConfig, "app"),
        (FlaskSyncConfig, "app"),
        (SanicAsyncConfig, "_app"),
        (SanicSyncConfig, "_app"),
        (StarletteAsyncConfig, "app"),
        (StarletteSyncConfig, "app"),
    ],
)
def test_config_preserves_positional_arguments(config_cls: type[Any], first_extension_field: "str | None") -> None:
    params = inspect.signature(config_cls).parameters
    assert list(params)[15:17] == ["alembic_config", "routing_config"]
    if first_extension_field:
        assert list(params)[17] == first_extension_field
    defaults = config_cls(connection_string="sqlite://")
    routing = RoutingConfig(engines={"default": ["sqlite://"]})
    args = (
        defaults.create_engine_callable,
        defaults.session_config,
        defaults.session_maker_class,
        None,
        defaults.engine_config,
        None,
        None,
        False,
        None,
        None,
        True,
        True,
        True,
        None,
        None,
        defaults.alembic_config,
        routing,
    )
    config = config_cls(*args, pagination_cursor_ttl=60, pagination_cursor_encrypted=True)
    assert config.alembic_config is defaults.alembic_config
    assert config.routing_config is routing
    assert config.pagination_cursor_ttl == 60
    assert config.pagination_cursor_encrypted is True


def test_alembic_signature_preserves_explicit_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    params = inspect.signature(GenericAlembicConfig).parameters
    assert next(iter(params)) == "script_config"
    assert params["script_location"].default == "migrations"
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_LOCATION", "env_migrations")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_CONFIG", "env.ini")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_VERSION_TABLE_NAME", "env_versions")
    config = SQLAlchemyAsyncConfig.from_env(
        connection_string="sqlite+aiosqlite://",
        alembic_config=GenericAlembicConfig("explicit.ini", script_location="migrations"),
    )
    assert config.alembic_config.script_config == "explicit.ini"
    assert config.alembic_config.script_location == "migrations"
    assert config.alembic_config.version_table_name == "env_versions"


def test_async_config_rejects_sync_session_class_with_routing_config() -> None:
    """Repeated attempts must fail before allocating a routing engine."""

    class _CustomSession(Session):
        pass

    engine_factory = MagicMock()
    config = SQLAlchemyAsyncConfig(
        create_engine_callable=engine_factory,
        routing_config=RoutingConfig(
            default_group="default",
            engines={"default": ["sqlite+aiosqlite:///:memory:"]},
        ),
        session_config=AsyncSessionConfig(sync_session_class=_CustomSession),
    )

    with pytest.raises(ImproperConfigurationError, match="sync_session_class"):
        config.create_session_maker()
    with pytest.raises(ImproperConfigurationError, match="sync_session_class"):
        config.create_session_maker()
    engine_factory.assert_not_called()
    assert config.session_maker is None

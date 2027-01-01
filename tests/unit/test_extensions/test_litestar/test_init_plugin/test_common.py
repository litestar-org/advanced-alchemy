from __future__ import annotations

import datetime as dt
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, cast, get_type_hints
from unittest.mock import MagicMock, patch

import pytest
from litestar import Litestar, MediaType, Request, Response, get
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import FromQuery
from litestar.plugins import InitPlugin
from litestar.status_codes import HTTP_500_INTERNAL_SERVER_ERROR
from litestar.testing import create_test_client
from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import Session

from advanced_alchemy.exceptions import ImproperConfigurationError, NotFoundError, RepositoryError
from advanced_alchemy.extensions.litestar import (
    SQLAlchemyInitPlugin,
    SQLAlchemyPlugin,
    SQLAlchemySerializationPlugin,
)
from advanced_alchemy.extensions.litestar._compat import (
    HAS_LITESTAR_PROVIDER,
    create_dependency_provider,
    get_provider_callable,
)
from advanced_alchemy.extensions.litestar._utils import _SCOPE_NAMESPACE  # pyright: ignore[reportPrivateUsage]
from advanced_alchemy.extensions.litestar.exception_handler import exception_to_http_response
from advanced_alchemy.extensions.litestar.plugins import SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from advanced_alchemy.extensions.litestar.plugins.init import plugin as init_plugin_module
from advanced_alchemy.extensions.litestar.plugins.init.config import sync as sync_config_module
from advanced_alchemy.extensions.litestar.plugins.init.config.common import SESSION_SCOPE_KEY
from advanced_alchemy.extensions.litestar.plugins.init.plugin import SQLAlchemySessionCleanupMiddleware

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from typing import Any

    from litestar.types import Scope
    from pytest import MonkeyPatch


@pytest.fixture(name="config_cls", params=[SQLAlchemySyncConfig, SQLAlchemyAsyncConfig])
def _config_cls(request: Any) -> type[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig]:
    """Return SQLAlchemy config class."""
    return request.param  # type:ignore[no-any-return]


def test_raise_improperly_configured_exception(config_cls: type[SQLAlchemySyncConfig]) -> None:
    """Test raise ImproperlyConfiguredException if both engine and connection string are provided."""
    with pytest.raises(ImproperConfigurationError):
        config_cls(connection_string="sqlite://", engine_instance=create_engine("sqlite://"))


def test_engine_config_dict_with_no_provided_config(
    config_cls: type[SQLAlchemySyncConfig],
) -> None:
    """Test engine_config_dict with no provided config."""
    config = config_cls()
    assert config.engine_config_dict.keys() == {"json_deserializer", "json_serializer"}


def test_session_config_dict_with_no_provided_config(
    config_cls: type[SQLAlchemySyncConfig],
) -> None:
    """Test session_config_dict with no provided config."""
    config = config_cls()
    # Config now includes file_object_raise_on_error in session info by default
    assert config.session_config_dict == {"info": {"file_object_raise_on_error": True}}


def test_config_create_engine_if_engine_instance_provided(
    config_cls: type[SQLAlchemySyncConfig],
) -> None:
    """Test create_engine if engine instance provided."""
    engine = create_engine("sqlite://")
    config = config_cls(engine_instance=engine)
    assert config.get_engine() == engine


def test_create_engine_if_no_engine_instance_or_connection_string_provided(
    config_cls: type[SQLAlchemySyncConfig],
) -> None:
    """Test create_engine if no engine instance or connection string provided."""
    config = config_cls()
    with pytest.raises(ImproperConfigurationError):
        config.get_engine()


def test_call_create_engine_callable_type_error_handling(
    config_cls: type[SQLAlchemySyncConfig],
    monkeypatch: MonkeyPatch,
) -> None:
    """If the dialect doesn't support JSON types, we get a ValueError.
    This should be handled by removing the JSON serializer/deserializer kwargs.
    """
    call_count = 0

    def side_effect(*args: Any, **kwargs: Any) -> None:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise TypeError()

    config = config_cls(connection_string="sqlite://")
    create_engine_callable_mock = MagicMock(side_effect=side_effect)
    monkeypatch.setattr(config, "create_engine_callable", create_engine_callable_mock)

    config.get_engine()

    assert create_engine_callable_mock.call_count == 2
    first_call, second_call = create_engine_callable_mock.mock_calls
    assert first_call.kwargs.keys() == {"json_deserializer", "json_serializer"}
    assert second_call.kwargs.keys() == set()


def test_create_session_maker_if_session_maker_provided(
    config_cls: type[SQLAlchemySyncConfig],
) -> None:
    """Test create_session_maker if session maker provided to config."""
    session_maker = MagicMock()
    config = config_cls(session_maker=session_maker)
    assert config.create_session_maker() == session_maker


def test_create_session_maker_if_no_session_maker_or_bind_provided(
    config_cls: type[SQLAlchemySyncConfig],
    monkeypatch: MonkeyPatch,
) -> None:
    """Test create_session_maker if no session maker or bind provided to config."""
    config = config_cls()
    create_engine_mock = MagicMock(return_value=create_engine("sqlite://"))
    monkeypatch.setattr(config, "get_engine", create_engine_mock)
    assert config.session_maker is None
    assert isinstance(config.create_session_maker(), config.session_maker_class)
    create_engine_mock.assert_called_once()


def test_create_session_instance_if_session_not_in_scope_state(
    config_cls: type[SQLAlchemySyncConfig],
) -> None:
    """Test provide_session if session not in scope state."""
    with patch(
        "advanced_alchemy.extensions.litestar._utils.get_aa_scope_state",
    ) as get_scope_state_mock:
        get_scope_state_mock.return_value = None
        config = config_cls()
        state = State()
        state[config.session_maker_app_state_key] = MagicMock()
        scope: Scope = {}  # type:ignore[assignment]
        assert isinstance(config.provide_session(state, scope), MagicMock)
        assert _SCOPE_NAMESPACE not in scope
        assert SESSION_SCOPE_KEY in scope["state"][_SCOPE_NAMESPACE]


def test_app_state(config_cls: type[SQLAlchemySyncConfig], monkeypatch: MonkeyPatch) -> None:
    """Test app_state."""
    config = config_cls(connection_string="sqlite://")
    with (
        patch.object(config, "create_session_maker") as create_session_maker_mock,
        patch.object(config, "get_engine") as create_engine_mock,
    ):
        assert config.create_app_state_items().keys() == {
            config.engine_app_state_key,
            config.session_maker_app_state_key,
        }
        create_session_maker_mock.assert_called_once()
        create_engine_mock.assert_called_once()


def test_namespace_resolution() -> None:
    @get("/")
    async def handler(param: FromQuery[dt.datetime], other_param: FromQuery[uuid.UUID]) -> None:
        return None

    Litestar([handler])


def test_init_plugin_registers_repository_error_handler_with_int_status_handler() -> None:
    """Verify integer status code handlers do not disable the default RepositoryError handler."""

    def custom_500_handler(_: Request[Any, Any, Any], __: Exception) -> Response[Any]:
        return Response(
            content={"detail": "custom 500"},
            media_type=MediaType.JSON,
            status_code=HTTP_500_INTERNAL_SERVER_ERROR,
        )

    config = SQLAlchemySyncConfig(connection_string="sqlite://")
    app = Litestar(
        route_handlers=[],
        exception_handlers={HTTP_500_INTERNAL_SERVER_ERROR: custom_500_handler},
        plugins=[SQLAlchemyInitPlugin(config=config)],
    )
    assert app.exception_handlers[HTTP_500_INTERNAL_SERVER_ERROR] is custom_500_handler
    assert app.exception_handlers[RepositoryError] is exception_to_http_response

    def custom_not_found_handler(_: Request[Any, Any, Any], __: NotFoundError) -> Response[Any]:
        return Response(content={"detail": "custom not found"}, media_type=MediaType.JSON, status_code=404)

    app_with_custom_repo_exc = Litestar(
        route_handlers=[],
        exception_handlers={
            HTTP_500_INTERNAL_SERVER_ERROR: custom_500_handler,
            NotFoundError: custom_not_found_handler,
        },
        plugins=[SQLAlchemyInitPlugin(config=config)],
    )
    assert RepositoryError not in app_with_custom_repo_exc.exception_handlers
    assert app_with_custom_repo_exc.exception_handlers[NotFoundError] is custom_not_found_handler


def test_init_plugin_does_not_mutate_module_signature_namespace() -> None:
    """Verify SQLAlchemyInitPlugin.on_app_init copies signature_namespace_values instead of mutating it."""

    class CustomSentinel:
        pass

    class CustomSyncConfig(SQLAlchemySyncConfig):
        @property
        def signature_namespace(self) -> dict[str, Any]:
            return {**super().signature_namespace, "CustomSentinel": CustomSentinel}

    before_keys = set(init_plugin_module.signature_namespace_values.keys())
    config = CustomSyncConfig(connection_string="sqlite://")
    app = Litestar(route_handlers=[], plugins=[SQLAlchemyInitPlugin(config=config)])

    assert app.signature_namespace["CustomSentinel"] is CustomSentinel
    assert "CustomSentinel" not in init_plugin_module.signature_namespace_values
    assert set(init_plugin_module.signature_namespace_values.keys()) == before_keys


def test_plugins_subclass_nominal_init_plugin() -> None:
    """All SQLAlchemy Litestar plugins inherit from nominal InitPlugin."""
    config = SQLAlchemySyncConfig(connection_string="sqlite://")
    assert isinstance(SQLAlchemyPlugin(config=config), InitPlugin)
    assert isinstance(SQLAlchemyInitPlugin(config=config), InitPlugin)
    assert isinstance(SQLAlchemySerializationPlugin(), InitPlugin)


def test_init_plugin_preserves_user_dependencies_and_signature_namespace() -> None:
    """User-provided dependencies and signature_namespace entries take precedence over plugin defaults."""

    class UserSentinel:
        pass

    def custom_engine_provider() -> str:
        return "custom-engine"

    def custom_session_provider() -> str:
        return "custom-session"

    config = SQLAlchemySyncConfig(connection_string="sqlite://")
    app = Litestar(
        route_handlers=[],
        dependencies={
            config.engine_dependency_key: create_dependency_provider(
                custom_engine_provider,
                key=config.engine_dependency_key,
                sync_to_thread=False,
            ),
            config.session_dependency_key: create_dependency_provider(
                custom_session_provider,
                key=config.session_dependency_key,
                sync_to_thread=False,
            ),
        },
        signature_namespace={"FilterTypes": UserSentinel},
        plugins=[SQLAlchemyInitPlugin(config=config)],
    )

    assert get_provider_callable(app.dependencies[config.engine_dependency_key]) is custom_engine_provider
    assert get_provider_callable(app.dependencies[config.session_dependency_key]) is custom_session_provider
    assert app.signature_namespace["FilterTypes"] is UserSentinel
    assert "Sequence" not in init_plugin_module.signature_namespace_values
    assert "SkipValidation" not in init_plugin_module.signature_namespace_values
    assert "pgproto.UUID" not in app.signature_namespace
    assert "uuid_utils.UUID" not in app.signature_namespace


def test_provide_engine_resolves_runtime_type_hints(
    config_cls: type[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig],
) -> None:
    """provide_engine type hints resolve at runtime without signature_namespace."""
    config = config_cls(connection_string="sqlite://")
    hints = get_type_hints(config.provide_engine)
    assert hints["state"] is State
    expected_return = AsyncEngine if issubclass(config_cls, SQLAlchemyAsyncConfig) else Engine
    assert hints["return"] is expected_return


def test_independent_apps_keep_default_state_and_scope_keys(
    config_cls: type[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig],
) -> None:
    """Separate Litestar apps with default configs keep default keys without _1 drift."""
    url = "sqlite+aiosqlite://" if issubclass(config_cls, SQLAlchemyAsyncConfig) else "sqlite://"
    config1 = config_cls(connection_string=url)
    config2 = config_cls(connection_string=url)

    Litestar(route_handlers=[], plugins=[SQLAlchemyInitPlugin(config=config1)])
    Litestar(route_handlers=[], plugins=[SQLAlchemyInitPlugin(config=config2)])

    assert config1.session_scope_key == SESSION_SCOPE_KEY
    assert config2.session_scope_key == SESSION_SCOPE_KEY
    assert config1.engine_app_state_key == "db_engine"
    assert config2.engine_app_state_key == "db_engine"
    assert config1.session_maker_app_state_key == "session_maker_class"
    assert config2.session_maker_app_state_key == "session_maker_class"


def test_single_app_deduplicates_multi_config_keys_and_rejects_colliding_custom_handler(
    config_cls: type[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig],
) -> None:
    """Multiple configs on one app deduplicate preset keys and reject colliding custom handlers."""
    url = "sqlite+aiosqlite://" if issubclass(config_cls, SQLAlchemyAsyncConfig) else "sqlite://"
    config1 = config_cls(connection_string=url, before_send_handler="autocommit")
    config2 = config_cls(
        connection_string=url,
        before_send_handler="autocommit",
        engine_dependency_key="other_engine",
        session_dependency_key="other_session",
    )

    Litestar(route_handlers=[], plugins=[SQLAlchemyInitPlugin(config=[config1, config2])])

    assert config1.session_scope_key == SESSION_SCOPE_KEY
    assert config2.session_scope_key == f"{SESSION_SCOPE_KEY}_1"
    assert config1.engine_app_state_key == "db_engine"
    assert config2.engine_app_state_key == "db_engine_1"
    assert config1.session_maker_app_state_key == "session_maker_class"
    assert config2.session_maker_app_state_key == "session_maker_class_1"

    def custom_before_send(_message: Any, _scope: Any) -> None:
        return None

    bad_config1 = config_cls(connection_string=url)
    bad_config2 = config_cls(
        connection_string=url,
        before_send_handler=custom_before_send,
        engine_dependency_key="other_engine",
        session_dependency_key="other_session",
    )
    with pytest.raises(ImproperConfigurationError):
        Litestar(route_handlers=[], plugins=[SQLAlchemyInitPlugin(config=[bad_config1, bad_config2])])


async def test_sync_lifespan_offloads_blocking_calls_via_sync_to_thread(monkeypatch: MonkeyPatch) -> None:
    """SQLAlchemySyncConfig.lifespan offloads create_all_metadata and disposal via sync_to_thread."""
    recorded_calls: list[Any] = []
    real_sync_to_thread = sync_config_module.sync_to_thread

    async def tracking_sync_to_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
        recorded_calls.append(fn)
        return await real_sync_to_thread(fn, *args, **kwargs)

    monkeypatch.setattr(sync_config_module, "sync_to_thread", tracking_sync_to_thread)

    config = SQLAlchemySyncConfig(connection_string="sqlite://", create_all=True)
    app = Litestar(route_handlers=[], plugins=[SQLAlchemyInitPlugin(config=config)])
    async with app.lifespan():
        pass

    assert any(getattr(fn, "__name__", None) == "create_all_metadata" for fn in recorded_calls)
    assert any(getattr(fn, "__name__", None) == "dispose" for fn in recorded_calls)
    assert sync_config_module.dispose_session_maker_sync in recorded_calls


@pytest.mark.parametrize(
    ("disable_di", "manage_lifespan", "expected_lifespan", "expected_di"),
    [
        (False, None, True, True),
        (True, None, False, False),
        (True, True, True, False),
        (False, False, False, True),
    ],
    ids=["defaults", "disable_di", "disable_di_manage_lifespan", "manage_lifespan_false"],
)
def test_disable_di_and_manage_lifespan_combinations(
    config_cls: type[SQLAlchemySyncConfig | SQLAlchemyAsyncConfig],
    disable_di: bool,
    manage_lifespan: bool | None,
    expected_lifespan: bool,
    expected_di: bool,
) -> None:
    """disable_di and manage_lifespan gate DI providers, session hooks, cleanup middleware, and lifespan."""
    is_async = issubclass(config_cls, SQLAlchemyAsyncConfig)
    url = "sqlite+aiosqlite://" if is_async else "sqlite://"
    config = config_cls(connection_string=url, disable_di=disable_di, manage_lifespan=manage_lifespan)

    @get("/check")
    def check_sync(db_engine: NamedDependency[Engine], db_session: NamedDependency[Session]) -> dict[str, bool]:
        return {
            "engine_ok": isinstance(db_engine, Engine),
            "session_ok": isinstance(db_session, Session),
        }

    @get("/check")
    async def check_async(
        db_engine: NamedDependency[AsyncEngine], db_session: NamedDependency[AsyncSession]
    ) -> dict[str, bool]:
        return {
            "engine_ok": isinstance(db_engine, AsyncEngine),
            "session_ok": isinstance(db_session, AsyncSession),
        }

    route_handlers = [check_async if is_async else check_sync] if expected_di else []
    app = Litestar(route_handlers=route_handlers, plugins=[SQLAlchemyPlugin(config=config)])

    assert (config.lifespan in app._lifespan_managers) is expected_lifespan
    assert (config.engine_dependency_key in app.dependencies) is expected_di
    assert (config.session_dependency_key in app.dependencies) is expected_di
    assert len(app.before_send or ()) == int(expected_di)
    has_cleanup_middleware = any(isinstance(mw, SQLAlchemySessionCleanupMiddleware) for mw in app.middleware)
    assert has_cleanup_middleware is expected_di

    if HAS_LITESTAR_PROVIDER:
        expected_engine_type = AsyncEngine if is_async else Engine
        assert (expected_engine_type in cast("dict[Any, Any]", app.dependencies)) is expected_di

    assert "FilterTypes" in app.signature_namespace
    assert RepositoryError in app.exception_handlers

    if expected_di:
        client_config = config_cls(connection_string=url, disable_di=disable_di, manage_lifespan=manage_lifespan)

        @asynccontextmanager
        async def _external_engine_lifespan(_app: Litestar) -> AsyncGenerator[None, None]:
            try:
                yield
            finally:
                if client_config.engine_instance is not None:
                    if isinstance(client_config.engine_instance, AsyncEngine):
                        await client_config.engine_instance.dispose()
                    else:
                        client_config.engine_instance.dispose()

        with create_test_client(
            route_handlers=route_handlers,
            plugins=[SQLAlchemyPlugin(config=client_config)],
            lifespan=None if expected_lifespan else [_external_engine_lifespan],
        ) as client:
            response = client.get("/check")
            assert response.status_code == 200
            assert response.json() == {"engine_ok": True, "session_ok": True}


def test_disable_di_and_manage_lifespan_apply_per_config() -> None:
    """Multiple configs in one plugin respect disable_di and manage_lifespan independently."""
    cfg_external_full = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite://", disable_di=True)
    cfg_external_lifespan = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite://",
        disable_di=True,
        manage_lifespan=True,
        bind_key="external_lifespan",
    )
    cfg_managed = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite://",
        engine_dependency_key="managed_engine",
        session_dependency_key="managed_session",
        bind_key="managed",
    )

    app = Litestar(
        route_handlers=[],
        plugins=[SQLAlchemyPlugin(config=[cfg_external_full, cfg_external_lifespan, cfg_managed])],
    )

    assert cfg_external_full.lifespan not in app._lifespan_managers
    assert cfg_external_lifespan.lifespan in app._lifespan_managers
    assert cfg_managed.lifespan in app._lifespan_managers

    assert "db_engine" not in app.dependencies
    assert "db_session" not in app.dependencies
    assert "managed_engine" in app.dependencies
    assert "managed_session" in app.dependencies

    cleanup_mws = [mw for mw in app.middleware if isinstance(mw, SQLAlchemySessionCleanupMiddleware)]
    assert len(cleanup_mws) == 1
    assert len(cleanup_mws[0].session_configs) == 1
    assert cfg_external_lifespan.engine_app_state_key != cfg_managed.engine_app_state_key


@pytest.mark.parametrize(
    "plugin_cls",
    [
        pytest.param(SQLAlchemyPlugin, id="composite"),
        pytest.param(SQLAlchemyInitPlugin, id="init"),
    ],
)
def test_separate_plugins_reject_colliding_dependency_keys(
    plugin_cls: type[SQLAlchemyPlugin | SQLAlchemyInitPlugin],
) -> None:
    """Separate SQLAlchemy plugins with colliding dependency keys raise ImproperConfigurationError."""
    async_cfg = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite://")
    sync_cfg = SQLAlchemySyncConfig(connection_string="sqlite://")

    with pytest.raises(ImproperConfigurationError, match="engine_dependency_key"):
        Litestar(route_handlers=[], plugins=[plugin_cls(config=async_cfg), plugin_cls(config=sync_cfg)])


def test_separate_plugins_allow_disabled_di_with_default_keys() -> None:
    """A second plugin with disable_di=True does not collide with default dependency keys."""
    enabled_cfg = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite://")
    disabled_cfg = SQLAlchemySyncConfig(connection_string="sqlite://", disable_di=True)

    app = Litestar(
        route_handlers=[],
        plugins=[SQLAlchemyPlugin(config=enabled_cfg), SQLAlchemyPlugin(config=disabled_cfg)],
    )

    assert "db_engine" in app.dependencies
    assert "db_session" in app.dependencies
    assert enabled_cfg.lifespan in app._lifespan_managers
    assert disabled_cfg.lifespan not in app._lifespan_managers

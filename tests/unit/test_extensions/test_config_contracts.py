"""Shared contract tests across framework SQLAlchemy configuration classes."""

from __future__ import annotations

from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from flask import Flask
from sanic import Sanic
from sanic_ext import Extend
from starlette.applications import Starlette
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse as StarletteJSONResponse
from starlette.routing import Route as StarletteRoute
from starlette.testclient import TestClient as StarletteTestClient

from advanced_alchemy.config import RoutingConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from advanced_alchemy.extensions.flask import (
    AdvancedAlchemy as FlaskAdvancedAlchemy,
)
from advanced_alchemy.extensions.flask import (
    SQLAlchemyAsyncConfig as FlaskAsyncConfig,
)
from advanced_alchemy.extensions.flask import (
    SQLAlchemySyncConfig as FlaskSyncConfig,
)
from advanced_alchemy.extensions.flask.config import serializer as flask_serializer
from advanced_alchemy.extensions.litestar import (
    SQLAlchemyAsyncConfig as LitestarAsyncConfig,
)
from advanced_alchemy.extensions.litestar import (
    SQLAlchemySyncConfig as LitestarSyncConfig,
)
from advanced_alchemy.extensions.sanic import (
    AdvancedAlchemy as SanicAdvancedAlchemy,
)
from advanced_alchemy.extensions.sanic import (
    SQLAlchemyAsyncConfig as SanicAsyncConfig,
)
from advanced_alchemy.extensions.sanic import (
    SQLAlchemySyncConfig as SanicSyncConfig,
)
from advanced_alchemy.extensions.sanic.config import serializer as sanic_serializer
from advanced_alchemy.extensions.starlette import (
    AdvancedAlchemy as StarletteAdvancedAlchemy,
)
from advanced_alchemy.extensions.starlette import (
    SQLAlchemyAsyncConfig as StarletteAsyncConfig,
)
from advanced_alchemy.extensions.starlette import (
    SQLAlchemySyncConfig as StarletteSyncConfig,
)
from advanced_alchemy.extensions.starlette.config import SessionMiddleware as StarletteSessionMiddleware
from advanced_alchemy.extensions.starlette.config import serializer as starlette_serializer
from advanced_alchemy.routing import RoutingAsyncSessionMaker, RoutingSyncSessionMaker
from advanced_alchemy.utils.dependencies import resolve_manage_lifespan
from advanced_alchemy.utils.serialization import decode_json

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


@pytest.mark.parametrize(
    ("serializer_fn", "module_path"),
    [
        pytest.param(flask_serializer, "advanced_alchemy.extensions.flask.config", id="flask"),
        pytest.param(sanic_serializer, "advanced_alchemy.extensions.sanic.config", id="sanic"),
        pytest.param(starlette_serializer, "advanced_alchemy.extensions.starlette.config", id="starlette"),
    ],
)
@pytest.mark.parametrize("payload", [{"a": 1, "b": "ok"}, [1, "two", {"three": 3}]])
def test_framework_json_serializers_skip_schema_dump_for_plain_dict_and_list(
    monkeypatch: pytest.MonkeyPatch,
    serializer_fn: Any,
    module_path: str,
    payload: Any,
) -> None:
    """Verify framework JSON serializers bypass schema_dump for plain dict and list inputs."""

    def _fail_schema_dump(_value: Any) -> Any:
        msg = "schema_dump should not be called for plain dict or list inputs"
        raise AssertionError(msg)

    monkeypatch.setattr(f"{module_path}.schema_dump", _fail_schema_dump)
    rendered = serializer_fn(payload)
    assert isinstance(rendered, str)
    assert decode_json(rendered) == payload


@pytest.mark.parametrize(
    "serializer_fn",
    [
        pytest.param(flask_serializer, id="flask"),
        pytest.param(sanic_serializer, id="sanic"),
        pytest.param(starlette_serializer, id="starlette"),
    ],
)
def test_framework_json_serializers_still_dump_custom_objects(serializer_fn: Any) -> None:
    """Verify framework JSON serializers still delegate objects with __dict__ through schema_dump."""

    class _Item:
        def __init__(self) -> None:
            self.name = "alpha"

    assert decode_json(serializer_fn(_Item())) == {"name": "alpha"}


@pytest.mark.parametrize(
    "serializer_fn",
    [
        pytest.param(flask_serializer, id="flask"),
        pytest.param(sanic_serializer, id="sanic"),
        pytest.param(starlette_serializer, id="starlette"),
    ],
)
def test_framework_json_serializers_dump_dataclass_list_subclass_as_object(serializer_fn: Any) -> None:
    """Verify framework JSON serializers delegate dataclass list subclasses through schema_dump."""

    @dataclass
    class _DataclassList(list[int]):
        total: int = 42

    payload = _DataclassList()
    payload.append(1)

    assert decode_json(serializer_fn(payload)) == {"total": 42}


@pytest.mark.parametrize(
    "serializer_fn",
    [
        pytest.param(flask_serializer, id="flask"),
        pytest.param(sanic_serializer, id="sanic"),
        pytest.param(starlette_serializer, id="starlette"),
    ],
)
def test_framework_json_serializers_encode_list_subclasses(serializer_fn: Any) -> None:
    """Verify framework JSON serializers encode list subclasses as JSON arrays."""

    class _CustomList(list[int]):
        pass

    assert decode_json(serializer_fn(_CustomList([1, 2, 3]))) == [1, 2, 3]


@pytest.mark.parametrize(
    ("config_cls", "connection_string"),
    [
        pytest.param(SQLAlchemySyncConfig, "postgresql://alice:s3cr3t@db.internal/app", id="base-sync"),
        pytest.param(SQLAlchemyAsyncConfig, "postgresql+asyncpg://alice:s3cr3t@db.internal/app", id="base-async"),
        pytest.param(LitestarSyncConfig, "postgresql://alice:s3cr3t@db.internal/app", id="litestar-sync"),
        pytest.param(LitestarAsyncConfig, "postgresql+asyncpg://alice:s3cr3t@db.internal/app", id="litestar-async"),
        pytest.param(StarletteSyncConfig, "postgresql://alice:s3cr3t@db.internal/app", id="starlette-sync"),
        pytest.param(StarletteAsyncConfig, "postgresql+asyncpg://alice:s3cr3t@db.internal/app", id="starlette-async"),
        pytest.param(SanicSyncConfig, "postgresql://alice:s3cr3t@db.internal/app", id="sanic-sync"),
        pytest.param(SanicAsyncConfig, "postgresql+asyncpg://alice:s3cr3t@db.internal/app", id="sanic-async"),
        pytest.param(FlaskSyncConfig, "postgresql://alice:s3cr3t@db.internal/app", id="flask-sync"),
        pytest.param(FlaskAsyncConfig, "postgresql+asyncpg://alice:s3cr3t@db.internal/app", id="flask-async"),
    ],
)
def test_config_repr_redacts_connection_string_passwords(config_cls: type[Any], connection_string: str) -> None:
    """Verify config repr includes a password-redacted connection string across all integrations."""
    cfg = config_cls(connection_string=connection_string)
    rendered = repr(cfg)
    assert "s3cr3t" not in rendered
    assert "connection_string=" in rendered
    assert "db.internal" in rendered


@pytest.mark.parametrize(
    ("config_cls", "connection_string", "expected_maker"),
    [
        pytest.param(StarletteSyncConfig, "sqlite:///:memory:", RoutingSyncSessionMaker, id="starlette-sync"),
        pytest.param(
            StarletteAsyncConfig,
            "sqlite+aiosqlite:///:memory:",
            RoutingAsyncSessionMaker,
            id="starlette-async",
        ),
        pytest.param(SanicSyncConfig, "sqlite:///:memory:", RoutingSyncSessionMaker, id="sanic-sync"),
        pytest.param(SanicAsyncConfig, "sqlite+aiosqlite:///:memory:", RoutingAsyncSessionMaker, id="sanic-async"),
        pytest.param(FlaskSyncConfig, "sqlite:///:memory:", RoutingSyncSessionMaker, id="flask-sync"),
        pytest.param(FlaskAsyncConfig, "sqlite+aiosqlite:///:memory:", RoutingAsyncSessionMaker, id="flask-async"),
    ],
)
def test_routing_create_session_maker_skips_eager_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
    config_cls: type[Any],
    connection_string: str,
    expected_maker: type[Any],
) -> None:
    """Verify routing create_session_maker does not construct a stray non-routing engine."""
    cfg = config_cls(
        routing_config=RoutingConfig(
            engines={"default": [connection_string], "read": [connection_string]},
        ),
    )

    def _fail_get_engine() -> Any:
        msg = "get_engine should not be called when routing_config is configured"
        raise AssertionError(msg)

    monkeypatch.setattr(cfg, "get_engine", _fail_get_engine)
    maker = cfg.create_session_maker()
    assert isinstance(maker, expected_maker)
    assert cfg.engine_instance is None


@pytest.mark.parametrize(
    "config_cls",
    [
        pytest.param(LitestarSyncConfig, id="litestar-sync"),
        pytest.param(LitestarAsyncConfig, id="litestar-async"),
        pytest.param(StarletteSyncConfig, id="starlette-sync"),
        pytest.param(StarletteAsyncConfig, id="starlette-async"),
        pytest.param(SanicSyncConfig, id="sanic-sync"),
        pytest.param(SanicAsyncConfig, id="sanic-async"),
        pytest.param(FlaskSyncConfig, id="flask-sync"),
        pytest.param(FlaskAsyncConfig, id="flask-async"),
    ],
)
def test_framework_configs_disable_di_and_manage_lifespan_defaults(config_cls: type[Any]) -> None:
    """Framework configs default disable_di=False and manage_lifespan=None without mutating on replace."""
    cfg = config_cls(connection_string="sqlite:///:memory:")
    assert cfg.disable_di is False
    assert cfg.manage_lifespan is None
    assert resolve_manage_lifespan(disable_di=cfg.disable_di, manage_lifespan=cfg.manage_lifespan) is True

    replaced = replace(cfg, disable_di=True)
    assert replaced.disable_di is True
    assert replaced.manage_lifespan is None
    assert resolve_manage_lifespan(disable_di=replaced.disable_di, manage_lifespan=replaced.manage_lifespan) is False


@pytest.mark.parametrize(
    ("config_cls", "connection_string"),
    [
        pytest.param(StarletteSyncConfig, "sqlite:///:memory:", id="sync"),
        pytest.param(StarletteAsyncConfig, "sqlite+aiosqlite:///:memory:", id="async"),
    ],
)
@pytest.mark.parametrize(
    ("disable_di", "manage_lifespan", "expected_lifespan", "expected_middleware"),
    [
        (False, None, True, True),
        (True, None, False, False),
        (True, True, True, False),
        (False, False, False, True),
    ],
    ids=["defaults", "disable_di", "disable_di_manage_lifespan", "manage_lifespan_false"],
)
def test_starlette_disable_di_and_manage_lifespan_combinations(
    config_cls: type[Any],
    connection_string: str,
    disable_di: bool,
    manage_lifespan: bool | None,
    expected_lifespan: bool,
    expected_middleware: bool,
) -> None:
    """Starlette/FastAPI respects disable_di and manage_lifespan without creating extra pools."""
    cfg = config_cls(connection_string=connection_string, disable_di=disable_di, manage_lifespan=manage_lifespan)
    alchemy = StarletteAdvancedAlchemy(cfg)

    async def check_endpoint(request: StarletteRequest) -> StarletteJSONResponse:
        session = alchemy.get_session(request)
        return StarletteJSONResponse({"session_ok": session is not None})

    @asynccontextmanager
    async def _external_lifespan(_app: Starlette) -> AsyncGenerator[None, None]:
        try:
            yield
        finally:
            if not expected_lifespan:
                await cfg.close_engine()

    app = Starlette(routes=[StarletteRoute("/check", check_endpoint)], lifespan=_external_lifespan)
    original_lifespan = app.router.lifespan_context
    alchemy.init_app(app)

    has_session_mw = any(cast("Any", mw.cls) is StarletteSessionMiddleware for mw in app.user_middleware)
    assert has_session_mw is expected_middleware
    assert (app.router.lifespan_context is not original_lifespan) is expected_lifespan
    assert (cfg.engine_instance is not None) is expected_lifespan
    assert hasattr(app.state, cfg.engine_key) is expected_lifespan
    assert app.state.advanced_alchemy is not None

    with StarletteTestClient(app=app) as client:
        if expected_middleware:
            response = client.get("/check")
            assert response.status_code == 200
            assert response.json() == {"session_ok": True}


@pytest.mark.parametrize(
    ("config_cls", "connection_string"),
    [
        pytest.param(SanicSyncConfig, "sqlite:///:memory:", id="sync"),
        pytest.param(SanicAsyncConfig, "sqlite+aiosqlite:///:memory:", id="async"),
    ],
)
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
def test_sanic_disable_di_and_manage_lifespan_combinations(
    monkeypatch: pytest.MonkeyPatch,
    config_cls: type[Any],
    connection_string: str,
    disable_di: bool,
    manage_lifespan: bool | None,
    expected_lifespan: bool,
    expected_di: bool,
) -> None:
    """Sanic respects disable_di and manage_lifespan for middleware, signals, and server lifecycle hooks."""
    monkeypatch.setattr(Extend, "_pre_registry", [])
    monkeypatch.setattr(Sanic, "test_mode", True)
    monkeypatch.setattr(Sanic, "_app_registry", {})

    app = Sanic(f"aa_disable_di_{config_cls.__name__}_{disable_di}_{manage_lifespan}")
    bootstrap = app.ext
    initial_req_mw = len(app.request_middleware)
    initial_resp_mw = len(app.response_middleware)
    initial_signals = Counter(route.name for route in app.signal_router.routes)

    cfg = config_cls(connection_string=connection_string, disable_di=disable_di, manage_lifespan=manage_lifespan)
    ext = SanicAdvancedAlchemy(sqlalchemy_config=cfg, sanic_app=app)
    ext.startup(bootstrap)

    after_signals = Counter(route.name for route in app.signal_router.routes)
    assert len(app.request_middleware) - initial_req_mw == int(expected_di)
    assert len(app.response_middleware) - initial_resp_mw == int(expected_di)
    assert (cfg.engine_instance is not None) is expected_lifespan
    assert after_signals["server.shutdown.after"] - initial_signals["server.shutdown.after"] == int(expected_lifespan)
    assert after_signals["server.init.before"] - initial_signals["server.init.before"] == int(
        expected_lifespan or expected_di
    )
    assert after_signals["http.lifecycle.complete"] - initial_signals["http.lifecycle.complete"] == int(expected_di)

    if expected_di and not expected_lifespan:
        fake_request = cast("Any", SimpleNamespace(app=app, ctx=SimpleNamespace()))
        assert cfg.get_engine_from_request(fake_request) is not None
        assert cfg.get_sessionmaker_from_request(fake_request) is not None


@pytest.mark.parametrize(
    ("config_cls", "connection_string", "is_async"),
    [
        pytest.param(FlaskSyncConfig, "sqlite:///:memory:", False, id="sync"),
        pytest.param(FlaskAsyncConfig, "sqlite+aiosqlite:///:memory:", True, id="async"),
    ],
)
@pytest.mark.parametrize("create_all", [False, True], ids=["create_all_false", "create_all_true"])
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
def test_flask_disable_di_and_manage_lifespan_combinations(
    monkeypatch: pytest.MonkeyPatch,
    config_cls: type[Any],
    connection_string: str,
    is_async: bool,
    create_all: bool,
    disable_di: bool,
    manage_lifespan: bool | None,
    expected_lifespan: bool,
    expected_di: bool,
) -> None:
    """Flask respects create_all, disable_di, and manage_lifespan without duplicate DDL."""
    app = Flask(__name__)
    cfg = config_cls(
        connection_string=connection_string,
        commit_mode="autocommit",
        create_all=create_all,
        disable_di=disable_di,
        manage_lifespan=manage_lifespan,
    )
    create_all_calls = 0
    original_create_all = cfg.create_all_metadata
    if is_async:

        async def _counted_async_create_all() -> None:
            nonlocal create_all_calls
            create_all_calls += 1
            await original_create_all()

        monkeypatch.setattr(cfg, "create_all_metadata", _counted_async_create_all)
    else:

        def _counted_sync_create_all() -> None:
            nonlocal create_all_calls
            create_all_calls += 1
            original_create_all()

        monkeypatch.setattr(cfg, "create_all_metadata", _counted_sync_create_all)

    ext = FlaskAdvancedAlchemy(cfg, app=app)
    try:
        assert app.extensions["advanced_alchemy"] is ext
        assert "database" in app.cli.commands
        assert bool(app.after_request_funcs.get(None)) is expected_di
        assert (cfg.engine_instance is not None) is (expected_di or expected_lifespan)
        assert create_all_calls == int(expected_lifespan and create_all)
        if is_async:
            assert ext.portal_provider.is_running is (expected_di or expected_lifespan)
    finally:
        if ext.portal_provider.is_running:
            ext.portal_provider.stop()

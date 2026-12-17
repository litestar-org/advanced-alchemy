"""Shared contract tests across framework SQLAlchemy configuration classes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from advanced_alchemy.config import RoutingConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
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
    SQLAlchemyAsyncConfig as SanicAsyncConfig,
)
from advanced_alchemy.extensions.sanic import (
    SQLAlchemySyncConfig as SanicSyncConfig,
)
from advanced_alchemy.extensions.sanic.config import serializer as sanic_serializer
from advanced_alchemy.extensions.starlette import (
    SQLAlchemyAsyncConfig as StarletteAsyncConfig,
)
from advanced_alchemy.extensions.starlette import (
    SQLAlchemySyncConfig as StarletteSyncConfig,
)
from advanced_alchemy.extensions.starlette.config import serializer as starlette_serializer
from advanced_alchemy.routing import RoutingAsyncSessionMaker, RoutingSyncSessionMaker
from advanced_alchemy.utils.serialization import decode_json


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

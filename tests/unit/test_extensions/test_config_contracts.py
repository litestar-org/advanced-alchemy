"""Shared contract tests across framework SQLAlchemy configuration classes."""

from __future__ import annotations

from typing import Any

import pytest

from advanced_alchemy.config import RoutingConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from advanced_alchemy.extensions.flask import (
    SQLAlchemyAsyncConfig as FlaskAsyncConfig,
)
from advanced_alchemy.extensions.flask import (
    SQLAlchemySyncConfig as FlaskSyncConfig,
)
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
from advanced_alchemy.extensions.starlette import (
    SQLAlchemyAsyncConfig as StarletteAsyncConfig,
)
from advanced_alchemy.extensions.starlette import (
    SQLAlchemySyncConfig as StarletteSyncConfig,
)
from advanced_alchemy.routing import RoutingAsyncSessionMaker, RoutingSyncSessionMaker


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

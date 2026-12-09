from __future__ import annotations

import asyncio
import logging
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Union, cast
from unittest.mock import MagicMock

import pytest
from pytest import FixtureRequest
from pytest_mock import MockerFixture
from sanic import HTTPResponse, Request, Sanic
from sanic.response import ResponseStream
from sanic_ext import Extend
from sanic_testing.testing import SanicTestClient  # type: ignore[import-untyped]
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import Session
from typing_extensions import assert_type

from advanced_alchemy.extensions.sanic import (
    AdvancedAlchemy,
    EngineConfig,
    SQLAlchemyAsyncConfig,
    SQLAlchemySyncConfig,
)

AnyConfig = Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]


@pytest.fixture()
def app(monkeypatch: pytest.MonkeyPatch) -> Sanic[Any, Any]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setattr(Extend, "_pre_registry", [])
    monkeypatch.setattr(Sanic, "test_mode", True)
    monkeypatch.setattr(Sanic, "_app_registry", {})
    return Sanic("TestSanic")


@pytest.fixture()
def client(app: Sanic[Any, Any]) -> SanicTestClient:
    return SanicTestClient(app=app)


@pytest.fixture()
def sync_config() -> SQLAlchemySyncConfig:
    return SQLAlchemySyncConfig(connection_string="sqlite+pysqlite://")


@pytest.fixture()
def async_config() -> SQLAlchemyAsyncConfig:
    return SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite://")


@pytest.fixture(params=["sync_config", "async_config"])
def config(request: FixtureRequest) -> AnyConfig:
    return cast(AnyConfig, request.getfixturevalue(request.param))


@pytest.fixture()
def alchemy(config: AnyConfig, app: Sanic[Any, Any]) -> AdvancedAlchemy:
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)
    return alchemy


@pytest.fixture()
def mock_close(mocker: MockerFixture, config: AnyConfig) -> MagicMock:
    if isinstance(config, SQLAlchemySyncConfig):
        return mocker.patch("sqlalchemy.orm.Session.close")
    return mocker.patch("sqlalchemy.ext.asyncio.AsyncSession.close")


@pytest.fixture()
def mock_commit(mocker: MockerFixture, config: AnyConfig) -> MagicMock:
    if isinstance(config, SQLAlchemySyncConfig):
        return mocker.patch("sqlalchemy.orm.Session.commit")
    return mocker.patch("sqlalchemy.ext.asyncio.AsyncSession.commit")


@pytest.fixture()
def mock_rollback(mocker: MockerFixture, config: AnyConfig) -> MagicMock:
    if isinstance(config, SQLAlchemySyncConfig):
        return mocker.patch("sqlalchemy.orm.Session.rollback")
    return mocker.patch("sqlalchemy.ext.asyncio.AsyncSession.rollback")


def test_infer_types_from_config(async_config: SQLAlchemyAsyncConfig, sync_config: SQLAlchemySyncConfig) -> None:
    if TYPE_CHECKING:
        sync_alchemy = AdvancedAlchemy(sqlalchemy_config=sync_config)
        async_alchemy = AdvancedAlchemy(sqlalchemy_config=async_config)

        assert_type(sync_alchemy.get_sync_engine(), Engine)
        assert_type(async_alchemy.get_async_engine(), AsyncEngine)


@pytest.mark.asyncio
async def test_sync_config_startup_registers_dependencies(sync_config: SQLAlchemySyncConfig) -> None:
    """Verify SQLAlchemySyncConfig.startup registers Engine and Session dependencies."""
    mock_app = MagicMock()
    mock_app.ctx = MagicMock()
    listeners: list[Any] = []
    mock_app.before_server_start.side_effect = listeners.append
    sync_config._app = mock_app

    mock_bootstrap = MagicMock()
    sync_config.startup(mock_bootstrap)
    assert len(listeners) == 1
    await listeners[0](mock_app)

    calls = mock_bootstrap.add_dependency.call_args_list
    registered_types = [call.args[0] for call in calls]
    assert Engine in registered_types
    assert Session in registered_types


def test_inject_engine(app: Sanic[Any, Any], alchemy: AdvancedAlchemy) -> None:
    @app.get("/")  # type: ignore[misc]
    async def handler(request: Request) -> HTTPResponse:
        assert isinstance(getattr(request.app.ctx, alchemy.get_config().engine_key), (Engine, AsyncEngine))
        return HTTPResponse(status=200)

    client = SanicTestClient(app=app)
    assert client.get("/")[1].status == 200  # pyright: ignore[reportOptionalMemberAccess,reportUnknownMemberType]


def test_request_ctx_stores_real_async_session(app: Sanic[Any, Any], async_config: SQLAlchemyAsyncConfig) -> None:
    """Verify async request middleware stores an AsyncSession on request.ctx and injects it via DI."""
    alchemy = AdvancedAlchemy(sqlalchemy_config=async_config)
    alchemy.register(app)
    seen: dict[str, Any] = {}

    @app.get("/async-session")  # type: ignore[misc]
    async def handler(request: Request, db_session: AsyncSession) -> HTTPResponse:
        ctx_session = getattr(request.ctx, async_config.session_key)
        seen["ctx_session"] = ctx_session
        seen["injected_session"] = db_session
        seen["helper_session"] = alchemy.get_async_session(request)
        return HTTPResponse(status=200)

    client = SanicTestClient(app=app)
    _, response = client.get("/async-session")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200
    assert isinstance(seen["ctx_session"], AsyncSession)
    assert seen["injected_session"] is seen["ctx_session"]
    assert seen["helper_session"] is seen["ctx_session"]


def test_request_ctx_stores_real_sync_session(app: Sanic[Any, Any], sync_config: SQLAlchemySyncConfig) -> None:
    """Verify sync request middleware stores a Session on request.ctx and injects it via DI."""
    alchemy = AdvancedAlchemy(sqlalchemy_config=sync_config)
    alchemy.register(app)
    seen: dict[str, Any] = {}

    @app.get("/sync-session")  # type: ignore[misc]
    async def handler(request: Request, db_session: Session) -> HTTPResponse:
        ctx_session = getattr(request.ctx, sync_config.session_key)
        seen["ctx_session"] = ctx_session
        seen["injected_session"] = db_session
        seen["helper_session"] = alchemy.get_sync_session(request)
        return HTTPResponse(status=200)

    client = SanicTestClient(app=app)
    _, response = client.get("/sync-session")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200
    assert isinstance(seen["ctx_session"], Session)
    assert seen["injected_session"] is seen["ctx_session"]
    assert seen["helper_session"] is seen["ctx_session"]


def test_get_session_from_request_fallback_creates_real_session(alchemy: AdvancedAlchemy, config: AnyConfig) -> None:
    """Verify AdvancedAlchemy.get_session creates a real session when request.ctx has none."""
    fake_request = SimpleNamespace(ctx=SimpleNamespace(), app=SimpleNamespace(ctx=SimpleNamespace()))
    session = alchemy.get_session(cast("Request", fake_request))
    try:
        expected_type = AsyncSession if isinstance(config, SQLAlchemyAsyncConfig) else Session
        assert isinstance(session, expected_type)
        assert getattr(fake_request.ctx, config.session_key) is session
    finally:
        if isinstance(session, AsyncSession):
            asyncio.run(session.close())
        else:
            session.close()


def test_async_autocommit_and_rollback(app: Sanic[Any, Any], tmp_path: Path) -> None:
    """Verify async session_handler commits on 2xx and rolls back on error or exception."""
    db_path = tmp_path / "sanic_async.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_path}",
        commit_mode="autocommit",
    )
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)

    @app.post("/ok")  # type: ignore[misc]
    async def create_ok(request: Request, db_session: AsyncSession) -> HTTPResponse:
        await db_session.execute(text("INSERT INTO items (name) VALUES ('committed')"))
        return HTTPResponse(status=201)

    @app.post("/fail")  # type: ignore[misc]
    async def create_fail(request: Request, db_session: AsyncSession) -> HTTPResponse:
        await db_session.execute(text("INSERT INTO items (name) VALUES ('rolled_back_status')"))
        return HTTPResponse(status=500)

    @app.post("/boom")  # type: ignore[misc]
    async def create_boom(request: Request, db_session: AsyncSession) -> HTTPResponse:
        await db_session.execute(text("INSERT INTO items (name) VALUES ('rolled_back_exc')"))
        msg = "boom"
        raise RuntimeError(msg)

    client = SanicTestClient(app=app)
    _, ok_response = client.post("/ok")  # pyright: ignore[reportUnknownMemberType]
    assert ok_response.status == 201

    _, fail_response = client.post("/fail")  # pyright: ignore[reportUnknownMemberType]
    assert fail_response.status == 500

    _, boom_response = client.post("/boom")  # pyright: ignore[reportUnknownMemberType]
    assert boom_response.status == 500

    with sqlite3.connect(db_path) as conn:
        rows = [row[0] for row in conn.execute("SELECT name FROM items").fetchall()]
    assert rows == ["committed"]


def test_sync_autocommit_and_rollback(app: Sanic[Any, Any], tmp_path: Path) -> None:
    """Verify sync session_handler commits on 2xx and rolls back on error or exception."""
    db_path = tmp_path / "sanic_sync.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemySyncConfig(
        connection_string=f"sqlite+pysqlite:///{db_path}",
        commit_mode="autocommit",
        engine_config=EngineConfig(connect_args={"check_same_thread": False}),
    )
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)

    @app.post("/ok")  # type: ignore[misc]
    async def create_ok(request: Request, db_session: Session) -> HTTPResponse:
        db_session.execute(text("INSERT INTO items (name) VALUES ('committed')"))
        return HTTPResponse(status=201)

    @app.post("/fail")  # type: ignore[misc]
    async def create_fail(request: Request, db_session: Session) -> HTTPResponse:
        db_session.execute(text("INSERT INTO items (name) VALUES ('rolled_back_status')"))
        return HTTPResponse(status=500)

    @app.post("/boom")  # type: ignore[misc]
    async def create_boom(request: Request, db_session: Session) -> HTTPResponse:
        db_session.execute(text("INSERT INTO items (name) VALUES ('rolled_back_exc')"))
        msg = "boom"
        raise RuntimeError(msg)

    client = SanicTestClient(app=app)
    _, ok_response = client.post("/ok")  # pyright: ignore[reportUnknownMemberType]
    assert ok_response.status == 201

    _, fail_response = client.post("/fail")  # pyright: ignore[reportUnknownMemberType]
    assert fail_response.status == 500

    _, boom_response = client.post("/boom")  # pyright: ignore[reportUnknownMemberType]
    assert boom_response.status == 500

    with sqlite3.connect(db_path) as conn:
        rows = [row[0] for row in conn.execute("SELECT name FROM items").fetchall()]
    assert rows == ["committed"]


def test_manual_commit_mode_does_not_autocommit(app: Sanic[Any, Any], tmp_path: Path) -> None:
    """Verify manual commit mode rolls back uncommitted writes on 2xx responses."""
    db_path = tmp_path / "sanic_manual.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_path}",
        commit_mode="manual",
    )
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)

    @app.post("/uncommitted")  # type: ignore[misc]
    async def create_uncommitted(request: Request, db_session: AsyncSession) -> HTTPResponse:
        await db_session.execute(text("INSERT INTO items (name) VALUES ('uncommitted')"))
        return HTTPResponse(status=200)

    client = SanicTestClient(app=app)
    _, response = client.post("/uncommitted")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200

    with sqlite3.connect(db_path) as conn:
        rows = [row[0] for row in conn.execute("SELECT name FROM items").fetchall()]
    assert rows == []


def test_async_commit_failure_returns_error_and_logs_at_error(
    app: Sanic[Any, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify autocommit failure returns 500, logs at ERROR, rolls back, and closes the session."""
    db_path = tmp_path / "sanic_commit_fail.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_path}",
        commit_mode="autocommit",
    )
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)

    async def failing_commit(_self: AsyncSession) -> None:
        msg = "commit exploded"
        raise RuntimeError(msg)

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)

    @app.post("/commit-fail")  # type: ignore[misc]
    async def create_fail(request: Request, db_session: AsyncSession) -> HTTPResponse:
        await db_session.execute(text("INSERT INTO items (name) VALUES ('lost')"))
        return HTTPResponse(status=201)

    with caplog.at_level(logging.ERROR, logger="advanced_alchemy.extensions.sanic"):
        client = SanicTestClient(app=app)
        _, response = client.post("/commit-fail")  # pyright: ignore[reportUnknownMemberType]

    assert response.status == 500
    assert any("Session commit failed" in rec.message for rec in caplog.records)
    with sqlite3.connect(db_path) as conn:
        rows = [row[0] for row in conn.execute("SELECT name FROM items").fetchall()]
    assert rows == []


def test_sync_commit_failure_returns_error_and_logs_at_error(
    app: Sanic[Any, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify sync autocommit failure returns 500, logs at ERROR, rolls back, and closes the session."""
    db_path = tmp_path / "sanic_sync_commit_fail.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemySyncConfig(
        connection_string=f"sqlite+pysqlite:///{db_path}",
        commit_mode="autocommit",
        engine_config=EngineConfig(connect_args={"check_same_thread": False}),
    )
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)

    def failing_commit(_self: Session) -> None:
        msg = "sync commit exploded"
        raise RuntimeError(msg)

    monkeypatch.setattr(Session, "commit", failing_commit)

    @app.post("/sync-commit-fail")  # type: ignore[misc]
    async def create_fail(request: Request, db_session: Session) -> HTTPResponse:
        db_session.execute(text("INSERT INTO items (name) VALUES ('lost')"))
        return HTTPResponse(status=201)

    with caplog.at_level(logging.ERROR, logger="advanced_alchemy.extensions.sanic"):
        client = SanicTestClient(app=app)
        _, response = client.post("/sync-commit-fail")  # pyright: ignore[reportUnknownMemberType]

    assert response.status == 500
    assert any("Session commit failed" in rec.message for rec in caplog.records)
    with sqlite3.connect(db_path) as conn:
        rows = [row[0] for row in conn.execute("SELECT name FROM items").fetchall()]
    assert rows == []


def test_non_db_route_does_not_eagerly_open_session(app: Sanic[Any, Any], async_config: SQLAlchemyAsyncConfig) -> None:
    """Verify routes that do not access a session never instantiate one."""
    alchemy = AdvancedAlchemy(sqlalchemy_config=async_config)
    alchemy.register(app)
    had_session: list[bool] = []

    @app.get("/health")  # type: ignore[misc]
    async def health(request: Request) -> HTTPResponse:
        had_session.append(hasattr(request.ctx, async_config.session_key))
        return HTTPResponse(status=200)

    client = SanicTestClient(app=app)
    _, response = client.get("/health")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200
    assert had_session == [False]


def test_streaming_response_keeps_session_open_then_closes_on_complete(
    app: Sanic[Any, Any],
    tmp_path: Path,
) -> None:
    """Verify ResponseStream keeps the session open during streaming and cleans up on http.lifecycle.complete."""
    db_path = tmp_path / "sanic_stream.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.execute("INSERT INTO items (name) VALUES ('streamed')")
        conn.commit()

    config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_path}")
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)
    captured_request: list[Request] = []

    @app.get("/stream")  # type: ignore[misc]
    async def stream_items(request: Request) -> ResponseStream:
        captured_request.append(request)

        async def streaming_fn(response: Any) -> None:
            session = alchemy.get_async_session(request)
            result = await session.execute(text("SELECT name FROM items"))
            names = [row[0] for row in result.fetchall()]
            await response.write(",".join(names))

        return ResponseStream(streaming_fn)

    client = SanicTestClient(app=app)
    _, response = client.get("/stream")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200
    assert response.text == "streamed"
    assert len(captured_request) == 1
    assert not hasattr(captured_request[0].ctx, config.session_key)


@pytest.mark.asyncio
async def test_lifecycle_complete_cleans_up_session_without_response_middleware(
    async_config: SQLAlchemyAsyncConfig,
) -> None:
    """Verify http.lifecycle.complete cleanup rolls back and closes sessions when on_response never runs."""
    conn_info = SimpleNamespace(ctx=SimpleNamespace())
    fake_request = SimpleNamespace(
        ctx=SimpleNamespace(), app=SimpleNamespace(ctx=SimpleNamespace()), conn_info=conn_info
    )
    session = async_config.get_session_from_request(cast("Request", fake_request))
    assert getattr(fake_request.ctx, async_config.session_key) is session
    assert getattr(conn_info.ctx, async_config.session_key) is fake_request

    await async_config._cleanup_request_from_conn_info(conn_info)  # pyright: ignore[reportPrivateUsage]

    assert not hasattr(fake_request.ctx, async_config.session_key)
    assert not hasattr(conn_info.ctx, async_config.session_key)


"""
def test_inject_session(app: Sanic, alchemy: AdvancedAlchemy, client: SanicTestClient) -> None:
    if isinstance(alchemy.sqlalchemy_config, SQLAlchemyAsyncConfig):
        app.ext.add_dependency(AsyncSession, alchemy.get_session_from_request)

        @app.get("/")
        async def handler(request: Request) -> HTTPResponse:
            assert isinstance(getattr(request.ctx, alchemy.session_key), AsyncSession)
            return HTTPResponse(status=200)

        assert client.get("/")[1].status == 200
    else:
        app.ext.add_dependency(Session, alchemy.get_session_from_request)

        @app.get("/")
        async def handler(request: Request) -> HTTPResponse:
            assert isinstance(getattr(request.ctx, alchemy.session_key), Session)
            return HTTPResponse(status=200)

        assert client.get("/")[1].status == 200
"""

"""
def test_session_no_autocommit(
    app: Sanic,
    alchemy: AdvancedAlchemy,
    client: SanicTestClient,
    mock_commit: MagicMock,
    mock_close: MagicMock,
) -> None:
    alchemy.autocommit_strategy = None
    app.ext.add_dependency(Session, alchemy.get_session)

    @app.get("/")
    def handler(session: Session) -> None:
        pass

    assert client.get("/")[1].status == 200
    mock_commit.assert_not_called()
    mock_close.assert_called_once()
"""

"""
def test_session_autocommit_always(
    app: Sanic,
    alchemy: AdvancedAlchemy,
    client: SanicTestClient,
    mock_commit: MagicMock,
    mock_close: MagicMock,
) -> None:
    alchemy.autocommit_strategy = "always"
    app.ext.add_dependency(Session, alchemy.get_session)

    @app.get("/")
    def handler(session: Session) -> None:
        pass

    assert client.get("/")[1].status == 200
    mock_commit.assert_called_once()
    mock_close.assert_called_once()
"""

"""
@pytest.mark.parametrize("status", [200, 201, 202, 204, 206])
def test_session_autocommit_match_status(
    app: Sanic,
    alchemy: AdvancedAlchemy,
    client: SanicTestClient,
    mock_commit: MagicMock,
    mock_close: MagicMock,
    mock_rollback: MagicMock,
    status: int,
) -> None:
    alchemy.autocommit_strategy = "match_status"
    app.ext.add_dependency(Session, alchemy.get_session)

    @app.get("/")
    def handler(session: Session) -> HTTPResponse:
        return HTTPResponse(status=status)

    client.get("/")
    mock_commit.assert_called_once()
    mock_close.assert_called_once()
    mock_rollback.assert_not_called()
"""

"""
@pytest.mark.parametrize("status", [300, 301, 305, 307, 308, 400, 401, 404, 450, 500, 900])
def test_session_autocommit_rollback_for_status(
    app: Sanic,
    alchemy: AdvancedAlchemy,
    client: SanicTestClient,
    mock_commit: MagicMock,
    mock_close: MagicMock,
    mock_rollback: MagicMock,
    status: int,
) -> None:
    alchemy.autocommit_strategy = "match_status"
    app.ext.add_dependency(Session, alchemy.get_session)

    @app.get("/")
    def handler(session: Session) -> HTTPResponse:
        return HTTPResponse(status=status)

    client.get("/")
    mock_commit.assert_not_called()
    mock_close.assert_called_once()
    mock_rollback.assert_called_once()
"""

"""
@pytest.mark.parametrize("autocommit_strategy", ["always", "match_status"])
def test_session_autocommit_close_on_exception(
    app: Sanic,
    alchemy: AdvancedAlchemy,
    client: SanicTestClient,
    mock_commit: MagicMock,
    mock_close: MagicMock,
    autocommit_strategy: CommitStrategy,
) -> None:
    alchemy.autocommit_strategy = autocommit_strategy
    mock_commit.side_effect = ValueError
    app.ext.add_dependency(Session, alchemy.get_session)

    @app.get("/")
    def handler(session: Session) -> None:
        pass

    client.get("/")
    mock_commit.assert_called_once()
    mock_close.assert_called_once()
"""

"""
def test_multiple_instances(app: Sanic) -> None:
    mock = MagicMock()
    config_1 = SQLAlchemySyncConfig(connection_string="sqlite+aiosqlite://")
    config_2 = SQLAlchemySyncConfig(connection_string="sqlite+aiosqlite:///test.db")

    alchemy_1 = AdvancedAlchemy(sqlalchemy_config=config_1)

    alchemy_2 = AdvancedAlchemy(
        sqlalchemy_config=config_2,
        engine_key="other_engine",
        session_key="other_session",
        session_maker_key="other_sessionmaker",
    )
    Extend.register(alchemy_1)
    Extend.register(alchemy_2)
    app.ext.add_dependency(Session, alchemy_1.get_session)
    app.ext.add_dependency(Session, alchemy_2.get_session)
    app.ext.add_dependency(Engine, alchemy_1.get_engine)
    app.ext.add_dependency(Engine, alchemy_2.get_engine)

    @app.get("/")
    async def handler(
        session_1: Session,
        session_2: Session,
        engine_1: Engine,
        engine_2: Engine,
    ) -> None:
        assert session_1 != session_2
        assert engine_1 != engine_2
        mock(session=session_1, engine=engine_1)
        mock(session=session_2, engine=engine_2)

    client = SanicTestClient(app=app)
    _response = client.get("/")

    assert alchemy_1.engine_key != alchemy_2.engine_key
    assert alchemy_1.session_maker_key != alchemy_2.session_maker_key
    assert alchemy_1.session_key != alchemy_2.session_key

    assert alchemy_1.get_engine() is not alchemy_2.get_engine()
    assert alchemy_1.get_sessionmaker() is not alchemy_2.get_sessionmaker()
"""


def test_sanic_multi_config_default_keys_do_not_collide(app: Sanic[Any, Any]) -> None:
    """Multiple Sanic configs with default keys reserve unique context keys on init_app."""
    c1 = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="primary")
    c2 = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="secondary")
    bootstrap = Extend(app)
    c1.init_app(app, bootstrap)
    c2.init_app(app, bootstrap)

    assert c1.session_key != c2.session_key
    assert c1.engine_key != c2.engine_key
    assert c1.session_maker_key != c2.session_maker_key


def test_sanic_response_stream_autocommit_commits_pre_stream_writes_async(app: Sanic[Any, Any], tmp_path: Path) -> None:
    """Verify async ResponseStream commits pre-stream writes under autocommit and cleans up afterward."""
    db_path = tmp_path / "sanic_stream_commit_async.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_path}", commit_mode="autocommit")
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)
    captured_request: list[Request] = []

    @app.get("/stream-write")  # type: ignore[misc]
    async def stream_write(request: Request) -> ResponseStream:
        captured_request.append(request)
        session = alchemy.get_async_session(request)
        await session.execute(text("INSERT INTO items (name) VALUES ('persisted')"))

        async def streaming_fn(response: Any) -> None:
            result = await session.execute(text("SELECT name FROM items"))
            names = [row[0] for row in result.fetchall()]
            await response.write(",".join(names))

        return ResponseStream(streaming_fn)

    client = SanicTestClient(app=app)
    _, response = client.get("/stream-write")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200
    assert response.text == "persisted"
    assert not hasattr(captured_request[0].ctx, config.session_key)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT name FROM items").fetchall() == [("persisted",)]


def test_sanic_response_stream_autocommit_commits_pre_stream_writes_sync(app: Sanic[Any, Any], tmp_path: Path) -> None:
    """Verify sync ResponseStream commits pre-stream writes under autocommit and cleans up afterward."""
    db_path = tmp_path / "sanic_stream_commit_sync.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{db_path}", commit_mode="autocommit")
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)
    captured_request: list[Request] = []

    @app.get("/stream-write-sync")  # type: ignore[misc]
    async def stream_write_sync(request: Request) -> ResponseStream:
        captured_request.append(request)
        session = alchemy.get_sync_session(request)
        session.execute(text("INSERT INTO items (name) VALUES ('persisted-sync')"))

        async def streaming_fn(response: Any) -> None:
            result = session.execute(text("SELECT name FROM items"))
            names = [row[0] for row in result.fetchall()]
            await response.write(",".join(names))

        return ResponseStream(streaming_fn)

    client = SanicTestClient(app=app)
    _, response = client.get("/stream-write-sync")  # pyright: ignore[reportUnknownMemberType]
    assert response.status == 200
    assert response.text == "persisted-sync"
    assert not hasattr(captured_request[0].ctx, config.session_key)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT name FROM items").fetchall() == [("persisted-sync",)]


@pytest.mark.parametrize("mode", ["async", "sync"])
def test_sanic_response_stream_first_open_and_error_rollback(
    app: Sanic[Any, Any],
    tmp_path: Path,
    mode: str,
) -> None:
    """Verify Sanic ResponseStream commits sessions opened in streaming_fn and rolls back mid-stream errors."""
    db_path = tmp_path / f"sanic_stream_{mode}.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE items (name TEXT NOT NULL)")
        conn.commit()

    config: AnyConfig = (
        SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_path}", commit_mode="autocommit")
        if mode == "async"
        else SQLAlchemySyncConfig(connection_string=f"sqlite:///{db_path}", commit_mode="autocommit")
    )
    alchemy = AdvancedAlchemy(sqlalchemy_config=config)
    alchemy.register(app)
    captured_requests: list[Request] = []

    @app.get("/stream-first-open")  # type: ignore[misc]
    async def stream_first_open(request: Request) -> ResponseStream:
        captured_requests.append(request)

        async def streaming_fn(response: Any) -> None:
            if isinstance(config, SQLAlchemyAsyncConfig):
                async_session = alchemy.get_async_session(request)
                await async_session.execute(text("INSERT INTO items (name) VALUES ('stream-open')"))
            else:
                sync_session = alchemy.get_sync_session(request)
                sync_session.execute(text("INSERT INTO items (name) VALUES ('stream-open')"))
            await response.write("ok")

        return ResponseStream(streaming_fn)

    @app.get("/stream-mid-fail")  # type: ignore[misc]
    async def stream_mid_fail(request: Request) -> ResponseStream:
        captured_requests.append(request)

        async def streaming_fn(response: Any) -> None:
            if isinstance(config, SQLAlchemyAsyncConfig):
                async_session = alchemy.get_async_session(request)
                await async_session.execute(text("INSERT INTO items (name) VALUES ('stream-fail')"))
            else:
                sync_session = alchemy.get_sync_session(request)
                sync_session.execute(text("INSERT INTO items (name) VALUES ('stream-fail')"))
            msg = "stream crash"
            raise RuntimeError(msg)

        return ResponseStream(streaming_fn)

    client = SanicTestClient(app=app)
    _, ok_response = client.get("/stream-first-open")  # pyright: ignore[reportUnknownMemberType]
    assert ok_response.status == 200
    assert ok_response.text == "ok"

    client.get("/stream-mid-fail")  # pyright: ignore[reportUnknownMemberType]

    assert all(not hasattr(req.ctx, config.session_key) for req in captured_requests)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT name FROM items").fetchall() == [("stream-open",)]

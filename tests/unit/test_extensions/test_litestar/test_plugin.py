import asyncio
import contextlib
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Optional, Union, cast

import pytest
from anyio import CancelScope, fail_after
from anyio.lowlevel import checkpoint
from litestar import Litestar, Request, WebSocket, get, websocket
from litestar.concurrency import sync_to_thread
from litestar.config.app import AppConfig
from litestar.config.compression import CompressionConfig
from litestar.datastructures import ImmutableState
from litestar.di import NamedDependency
from litestar.exceptions import LitestarException
from litestar.middleware import ASGIMiddleware
from litestar.response import Stream
from litestar.testing import TestClient
from litestar.types import ASGIApp, Message, Receive, ReceiveMessage, Scope, Send
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, Session

from advanced_alchemy._listeners import is_async_context
from advanced_alchemy.base import BigIntPrimaryKey
from advanced_alchemy.extensions.litestar import (
    SQLAlchemyAsyncConfig,
    SQLAlchemyInitPlugin,
    SQLAlchemyPlugin,
    SQLAlchemySyncConfig,
)
from advanced_alchemy.extensions.litestar._utils import (
    _SCOPE_NAMESPACE,
    delete_aa_scope_state,
    get_aa_scope_state,
    set_aa_scope_state,
)
from advanced_alchemy.extensions.litestar.plugins.init import plugin as init_plugin_module
from tests.unit.test_extensions.test_litestar.conftest import LITESTAR_NO_LOGGING_KWARGS


def test_litestar_is_async_context(tmp_path: Path) -> None:
    """Test that is_async_context is set correctly in Litestar dependency injection."""
    db_path = tmp_path / "litestar_context_test.db"

    class Base(DeclarativeBase):
        pass

    class SyncModel(BigIntPrimaryKey, Base):  # type: ignore
        __tablename__ = "sync_model_litestar_test"
        name: Mapped[str]

    class AsyncModel(BigIntPrimaryKey, Base):  # type: ignore
        __tablename__ = "async_model_litestar_test"
        name: Mapped[str]

    @get("/sync")
    def sync_route(db_session: NamedDependency[Session]) -> dict[str, Any]:
        instance = db_session.execute(select(SyncModel).where(SyncModel.id == 1)).scalar_one()
        return {"id": instance.id, "name": instance.name, "is_async_context": is_async_context()}

    @get("/async")
    async def async_route(db_session: NamedDependency[AsyncSession]) -> dict[str, Any]:
        instance = await db_session.execute(select(AsyncModel).where(AsyncModel.id == 1))
        scalar_instance = instance.scalar_one()
        return {"id": scalar_instance.id, "name": scalar_instance.name, "is_async_context": is_async_context()}

    sync_config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{db_path}")
    sync_plugin = SQLAlchemyInitPlugin(config=sync_config)

    @get("/test_sync")
    def sync_handler(db_session: NamedDependency[Session]) -> dict[str, Any]:
        return {"is_async": is_async_context()}

    sync_app = Litestar(route_handlers=[sync_handler], plugins=[sync_plugin])

    with sync_config.get_engine().begin() as conn:
        Base.metadata.create_all(conn)

    with TestClient(app=sync_app) as sync_client:
        response = sync_client.get("/test_sync")
        assert response.status_code == 200
        assert response.json() == {"is_async": True}

    async_config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_path}")
    async_plugin = SQLAlchemyInitPlugin(config=async_config)

    @get("/test_async")
    async def async_handler(db_session: NamedDependency[AsyncSession]) -> dict[str, Any]:
        return {"is_async": is_async_context()}

    async_app = Litestar(route_handlers=[async_handler], plugins=[async_plugin])

    async def create_async_tables() -> None:
        async with async_config.get_engine().begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    import asyncio

    asyncio.run(create_async_tables())

    with TestClient(app=async_app) as async_client:
        response = async_client.get("/test_async")
        assert response.status_code == 200
        assert response.json() == {"is_async": True}


def test_plugin_is_async_context(tmp_path: Path) -> None:
    """Test that is_async_context is set correctly via plugin dependency injection."""
    db_path = tmp_path / "litestar_plugin_context.db"

    class Base(DeclarativeBase):
        pass

    class SyncModel(BigIntPrimaryKey, Base):  # type: ignore
        __tablename__ = "sync_model_litestar_test"
        name: Mapped[str]

    class AsyncModel(BigIntPrimaryKey, Base):  # type: ignore
        __tablename__ = "async_model_litestar_test"
        name: Mapped[str]

    @get("/sync")
    def sync_route(db_session: NamedDependency[Session]) -> dict[str, Any]:
        instance = db_session.execute(select(SyncModel).where(SyncModel.id == 1)).scalar_one()
        return {"id": instance.id, "name": instance.name, "is_async_context": is_async_context()}

    @get("/async")
    async def async_route(db_session: NamedDependency[AsyncSession]) -> dict[str, Any]:
        instance = await db_session.execute(select(AsyncModel).where(AsyncModel.id == 1))
        scalar_instance = instance.scalar_one()
        return {"id": scalar_instance.id, "name": scalar_instance.name, "is_async_context": is_async_context()}

    sync_config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{db_path}")
    sync_plugin = SQLAlchemyInitPlugin(config=sync_config)

    @get("/test_sync_plugin")
    def sync_plugin_handler(db_session: NamedDependency[Session]) -> dict[str, Any]:  # type: ignore[arg-type]
        return {"is_async": is_async_context()}

    sync_app = Litestar(route_handlers=[sync_plugin_handler], plugins=[sync_plugin])

    with sync_config.get_engine().begin() as conn:
        Base.metadata.create_all(conn)

    with TestClient(app=sync_app) as sync_client:
        response = sync_client.get("/test_sync_plugin")
        assert response.status_code == 200
        assert response.json() == {"is_async": True}

    async_config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_path}")
    async_plugin = SQLAlchemyInitPlugin(config=async_config)

    @get("/test_async_plugin")
    async def async_plugin_handler(db_session: NamedDependency[AsyncSession]) -> dict[str, Any]:  # type: ignore[arg-type]
        return {"is_async": is_async_context()}

    async_app = Litestar(route_handlers=[async_plugin_handler], plugins=[async_plugin])

    async def create_async_tables() -> None:
        async with async_config.get_engine().begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    import asyncio

    asyncio.run(create_async_tables())

    with TestClient(app=async_app) as async_client:
        response = async_client.get("/test_async_plugin")
        assert response.status_code == 200
        assert response.json() == {"is_async": True}


@pytest.mark.filterwarnings("error:Call to deprecated function 'set_async_context':DeprecationWarning")
@pytest.mark.parametrize("is_async", [True, False])
def test_provide_session_does_not_call_deprecated_set_async_context(tmp_path: Path, is_async: bool) -> None:
    """Providing a session must not emit the ``set_async_context`` deprecation warning."""
    db_path = tmp_path / "litestar_deprecation_test.db"
    config: Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]
    if is_async:
        config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_path}")

        @get("/")
        async def handler(db_session: NamedDependency[AsyncSession]) -> None:
            return None

    else:
        config = SQLAlchemySyncConfig(connection_string=f"sqlite:///{db_path}")

        @get("/", sync_to_thread=False)
        def handler(db_session: NamedDependency[Session]) -> None:
            return None

    app = Litestar(route_handlers=[handler], plugins=[SQLAlchemyInitPlugin(config=config)])

    with TestClient(app=app) as client:
        response = client.get("/")
        assert response.status_code == 200


@pytest.mark.parametrize("is_async", [True, False])
def test_litestar_lifespan_disposes_engine_with_custom_app_state_key(
    is_async: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Litestar lifespan disposes engines keyed by engine_app_state_key (not engine_dependency_key)."""
    disposed_engines: list[Any] = []
    config: Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]
    engine: Any
    if is_async:
        config = SQLAlchemyAsyncConfig(
            connection_string="sqlite+aiosqlite:///:memory:",
            engine_dependency_key="custom_engine_dep",
            engine_app_state_key="custom_engine_state",
        )
        engine = config.get_engine()
        orig_dispose = type(engine).dispose

        async def _track_async_dispose(self: Any, *args: Any, **kwargs: Any) -> Any:
            disposed_engines.append(self)
            return await orig_dispose(self, *args, **kwargs)

        monkeypatch.setattr(type(engine), "dispose", _track_async_dispose)
    else:
        config = SQLAlchemySyncConfig(
            connection_string="sqlite:///:memory:",
            engine_dependency_key="custom_engine_dep",
            engine_app_state_key="custom_engine_state",
        )
        engine = config.get_engine()
        orig_sync_dispose = type(engine).dispose

        def _track_sync_dispose(self: Any, *args: Any, **kwargs: Any) -> Any:
            disposed_engines.append(self)
            return orig_sync_dispose(self, *args, **kwargs)

        monkeypatch.setattr(type(engine), "dispose", _track_sync_dispose)

    app = Litestar(plugins=[SQLAlchemyInitPlugin(config=config)])
    with TestClient(app=app):
        pass

    assert engine in disposed_engines


@pytest.mark.parametrize("is_async", [True, False])
async def test_compressed_stream_disconnect_rolls_back_and_closes_session(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    is_async: bool,
) -> None:
    """Abandoning a compressed stream before its first chunk rolls back and releases the session."""
    db_path = tmp_path / "compressed_stream_disconnect.db"
    stream_started = asyncio.Event()
    rollback_threads: list[int] = []
    loop_thread_id = threading.get_ident()
    config: Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]

    if is_async:
        config = SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{db_path}",
            before_send_handler="autocommit",
        )

        @get("/download")
        async def download(db_session: NamedDependency[AsyncSession]) -> Stream:
            event.listen(
                db_session.sync_session, "after_rollback", lambda _s: rollback_threads.append(threading.get_ident())
            )
            await db_session.execute(text("INSERT INTO items (name) VALUES ('pending')"))
            return _blocking_stream(stream_started)

    else:
        config = SQLAlchemySyncConfig(
            connection_string=f"sqlite:///{db_path}",
            before_send_handler="autocommit",
        )

        @get("/download", sync_to_thread=True)
        def download(db_session: NamedDependency[Session]) -> Stream:
            event.listen(db_session, "after_rollback", lambda _s: rollback_threads.append(threading.get_ident()))
            db_session.execute(text("INSERT INTO items (name) VALUES ('pending')"))
            return _blocking_stream(stream_started)

    app = Litestar(
        route_handlers=[download],
        plugins=[SQLAlchemyPlugin(config=config)],
        compression_config=CompressionConfig(backend="gzip"),
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    scope = _http_scope(create_scope, "/download", accept_gzip=True)

    async with app.lifespan():
        if isinstance(config, SQLAlchemyAsyncConfig):
            async with config.get_engine().begin() as conn:
                await conn.execute(text("CREATE TABLE items (name TEXT)"))
        else:
            with config.get_engine().begin() as sync_conn:
                sync_conn.execute(text("CREATE TABLE items (name TEXT)"))

        sent = await _run_asgi(app, scope, disconnect_on=stream_started)

        assert sent == []
        assert config.get_engine().pool.checkedout() == 0
        assert len(rollback_threads) == 1
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        if not is_async:
            assert rollback_threads[0] != loop_thread_id

        if isinstance(config, SQLAlchemyAsyncConfig):
            async with config.get_session() as check_async_session:
                count = (await check_async_session.execute(text("SELECT COUNT(*) FROM items"))).scalar_one()
        else:
            with config.get_session() as check_sync_session:
                count = check_sync_session.execute(text("SELECT COUNT(*) FROM items")).scalar_one()
        assert count == 0


@pytest.mark.parametrize("reopen_transaction", [False, True])
async def test_compressed_stream_disconnect_preserves_manual_commit(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    reopen_transaction: bool,
) -> None:
    """Exit cleanup closes the session after a manual commit and preserves the committed row."""
    stream_started = asyncio.Event()
    close_completed = asyncio.Event()
    rollbacks: list[Session] = []
    config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{tmp_path / 'manual_commit.db'}")

    @get("/download")
    async def download(db_session: NamedDependency[AsyncSession]) -> Stream:
        event.listen(db_session.sync_session, "after_rollback", rollbacks.append)
        original_close = db_session.close

        async def tracked_close() -> None:
            await original_close()
            close_completed.set()

        db_session.close = tracked_close  # type: ignore[method-assign]
        await db_session.execute(text("INSERT INTO items (name) VALUES ('saved')"))
        await db_session.commit()
        if reopen_transaction:
            await db_session.execute(text("SELECT name FROM items"))
        return _blocking_stream(stream_started)

    app = Litestar(
        route_handlers=[download],
        plugins=[SQLAlchemyPlugin(config=config)],
        compression_config=CompressionConfig(backend="gzip"),
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    scope = _http_scope(create_scope, "/download", accept_gzip=True)

    async with app.lifespan():
        async with config.get_engine().begin() as conn:
            await conn.execute(text("CREATE TABLE items (name TEXT)"))

        sent = await _run_asgi(app, scope, disconnect_on=stream_started)

        assert sent == []
        assert close_completed.is_set()
        assert len(rollbacks) == int(reopen_transaction)
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        assert config.get_engine().pool.checkedout() == 0
        async with config.get_session() as check_session:
            count = (await check_session.execute(text("SELECT COUNT(*) FROM items"))).scalar_one()
        assert count == 1


@pytest.mark.parametrize("before_send_handler", [None, "autocommit"])
@pytest.mark.parametrize("is_async", [True, False])
async def test_session_used_in_stream_body_is_closed_on_exit(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    is_async: bool,
    before_send_handler: Any,
) -> None:
    """A stream body that queries after the response started does not keep its connection."""
    sessions: list[Any] = []
    config: Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]

    if is_async:
        config = SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{tmp_path / 'stream_body.db'}",
            before_send_handler=before_send_handler,
        )

        @get("/download")
        async def download(db_session: NamedDependency[AsyncSession]) -> Stream:
            sessions.append(db_session)

            async def body() -> AsyncIterator[bytes]:
                await db_session.execute(text("SELECT 1"))
                yield b"data"

            return Stream(body())

    else:
        config = SQLAlchemySyncConfig(
            connection_string=f"sqlite:///{tmp_path / 'stream_body.db'}",
            before_send_handler=before_send_handler,
        )

        @get("/download")
        async def download(db_session: NamedDependency[Session]) -> Stream:
            sessions.append(db_session)

            async def body() -> AsyncIterator[bytes]:
                await sync_to_thread(db_session.execute, text("SELECT 1"))
                yield b"data"

            return Stream(body())

    app = Litestar(route_handlers=[download], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS)
    scope = _http_scope(create_scope, "/download")
    body_sent = asyncio.Event()
    chunks: list[bytes] = []

    async def receive() -> ReceiveMessage:
        await body_sent.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            chunks.append(message["body"])
            if not message["more_body"]:
                body_sent.set()

    async with app.lifespan():
        await asyncio.wait_for(app(scope, receive, send), timeout=5)  # type: ignore[arg-type]

        assert b"".join(chunks) == b"data"
        assert not sessions[0].in_transaction()
        assert config.get_engine().pool.checkedout() == 0


async def test_compressed_stream_error_before_first_chunk_closes_session(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
) -> None:
    """Raising before the first compressed stream chunk rolls back and releases the session."""
    db_path = tmp_path / "compressed_stream_error.db"
    rollback_threads: list[int] = []
    sent: list[Message] = []
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_path}",
        before_send_handler="autocommit",
    )

    @get("/download")
    async def download(db_session: NamedDependency[AsyncSession]) -> Stream:
        event.listen(
            db_session.sync_session, "after_rollback", lambda _s: rollback_threads.append(threading.get_ident())
        )
        await db_session.execute(text("SELECT 1"))

        async def body() -> AsyncIterator[bytes]:
            if sent:
                yield b""
            msg = "stream failed before first chunk"
            raise RuntimeError(msg)

        return Stream(body())

    app = Litestar(
        route_handlers=[download],
        plugins=[SQLAlchemyPlugin(config=config)],
        compression_config=CompressionConfig(backend="gzip"),
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    scope = _http_scope(create_scope, "/download", accept_gzip=True)

    async with app.lifespan():
        with pytest.raises(LitestarException):
            await _run_asgi(app, scope, disconnect_on=asyncio.Event(), sent=sent)

        assert sent == []
        assert len(rollback_threads) == 1
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        assert config.get_engine().pool.checkedout() == 0


@pytest.mark.parametrize("cancel_mode", ["anyio", "asyncio"])
async def test_cancelled_request_cleans_up_async_session(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    cancel_mode: str,
) -> None:
    """AnyIO cancellation runs shielded cleanup; single asyncio cancel closes and re-raises."""
    db_path = tmp_path / f"cancelled_request_{cancel_mode}.db"
    handler_entered = asyncio.Event()
    close_completed = asyncio.Event()
    never = asyncio.Event()
    rollback_threads: list[int] = []
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_path}",
        before_send_handler="autocommit",
    )

    @get("/slow")
    async def slow(db_session: NamedDependency[AsyncSession]) -> dict[str, str]:
        event.listen(
            db_session.sync_session, "after_rollback", lambda _s: rollback_threads.append(threading.get_ident())
        )
        await db_session.execute(text("SELECT 1"))
        original_close = db_session.close

        async def tracked_close() -> None:
            await checkpoint()
            await original_close()
            close_completed.set()

        db_session.close = tracked_close  # type: ignore[method-assign]
        handler_entered.set()
        await never.wait()
        return {"status": "ok"}

    app = Litestar(route_handlers=[slow], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS)
    scope = _http_scope(create_scope, "/slow")

    async def receive() -> ReceiveMessage:
        await never.wait()
        return {"type": "http.disconnect"}

    async def send(_message: Message) -> None:
        return None

    async with app.lifespan():
        if cancel_mode == "anyio":
            cancel_scope = CancelScope()

            async def trigger_cancel() -> None:
                await handler_entered.wait()
                cancel_scope.cancel()

            with fail_after(5):
                canceller = asyncio.create_task(trigger_cancel())
                try:
                    with cancel_scope:
                        await app(scope, receive, send)  # type: ignore[arg-type]
                finally:
                    canceller.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await canceller

            assert cancel_scope.cancelled_caught
        else:
            request_task = asyncio.create_task(app(scope, receive, send))  # type: ignore[arg-type]
            try:
                await asyncio.wait_for(handler_entered.wait(), timeout=5)
                request_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(request_task, timeout=5)
            finally:
                if not request_task.done():
                    request_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await request_task

        assert close_completed.is_set()
        assert len(rollback_threads) == 1
        assert config.get_engine().pool.checkedout() == 0
        assert get_aa_scope_state(scope, config.session_scope_key) is None


@pytest.mark.parametrize("cancel_mode", ["anyio", "asyncio"])
async def test_async_autocommit_cancel_during_commit_rolls_back(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    cancel_mode: str,
) -> None:
    """Cancelling a request while autocommit is committing rolls back and fires ``after_rollback``."""
    cancel_scope = CancelScope()
    request_tasks: list[asyncio.Task[None]] = []
    rollbacks: list[Session] = []
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'cancel_during_commit.db'}",
        before_send_handler="autocommit",
    )

    @get("/save")
    async def save(db_session: NamedDependency[AsyncSession]) -> dict[str, str]:
        event.listen(db_session.sync_session, "after_rollback", rollbacks.append)
        await db_session.execute(text("INSERT INTO items (name) VALUES ('pending')"))

        async def cancelled_commit() -> None:
            if cancel_mode == "anyio":
                cancel_scope.cancel()
            else:
                request_tasks[0].cancel()
            await checkpoint()

        db_session.commit = cancelled_commit  # type: ignore[method-assign]
        return {"status": "ok"}

    app = Litestar(route_handlers=[save], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS)
    scope = _http_scope(create_scope, "/save")
    sent: list[Message] = []

    async def receive() -> ReceiveMessage:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    async def request() -> None:
        with cancel_scope:
            await app(scope, receive, send)  # type: ignore[arg-type]

    async with app.lifespan():
        async with config.get_engine().begin() as conn:
            await conn.execute(text("CREATE TABLE items (name TEXT)"))

        request_tasks.append(asyncio.create_task(request()))
        await asyncio.wait(request_tasks, timeout=5)

        assert request_tasks[0].done()
        assert cancel_scope.cancelled_caught is (cancel_mode == "anyio")
        assert request_tasks[0].cancelled() is (cancel_mode == "asyncio")
        assert sent == []
        assert len(rollbacks) == 1
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        assert config.get_engine().pool.checkedout() == 0
        async with config.get_session() as check_session:
            count = (await check_session.execute(text("SELECT COUNT(*) FROM items"))).scalar_one()
        assert count == 0

    current = asyncio.current_task()
    assert [task for task in asyncio.all_tasks() if task is not current] == []


@pytest.mark.parametrize("cancel_mode", ["anyio", "asyncio"])
async def test_async_autocommit_cancel_during_close_finishes_closing(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    cancel_mode: str,
) -> None:
    """Cancelling after commit during close still closes the session under shielded exit cleanup."""
    cancel_scope = CancelScope()
    request_tasks: list[asyncio.Task[None]] = []
    close_completed = asyncio.Event()
    close_attempts = 0
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'cancel_during_close.db'}",
        before_send_handler="autocommit",
    )

    @get("/save")
    async def save(db_session: NamedDependency[AsyncSession]) -> dict[str, str]:
        await db_session.execute(text("INSERT INTO items (name) VALUES ('saved')"))
        original_close = db_session.close

        async def cancelled_first_close() -> None:
            nonlocal close_attempts
            close_attempts += 1
            if close_attempts == 1:
                if cancel_mode == "anyio":
                    cancel_scope.cancel()
                else:
                    request_tasks[0].cancel()
                await checkpoint()
            await original_close()
            close_completed.set()

        db_session.close = cancelled_first_close  # type: ignore[method-assign]
        return {"status": "ok"}

    app = Litestar(route_handlers=[save], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS)
    scope = _http_scope(create_scope, "/save")

    async def receive() -> ReceiveMessage:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_message: Message) -> None:
        return None

    async def request() -> None:
        with cancel_scope:
            await app(scope, receive, send)  # type: ignore[arg-type]

    async with app.lifespan():
        async with config.get_engine().begin() as conn:
            await conn.execute(text("CREATE TABLE items (name TEXT)"))

        request_tasks.append(asyncio.create_task(request()))
        await asyncio.wait(request_tasks, timeout=5)

        assert request_tasks[0].done()
        assert close_completed.is_set()
        assert close_attempts == 2
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        assert config.get_engine().pool.checkedout() == 0
        async with config.get_session() as check_session:
            count = (await check_session.execute(text("SELECT COUNT(*) FROM items"))).scalar_one()
        assert count == 1


async def test_sync_before_send_cancel_does_not_double_close_session(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
) -> None:
    """Cancelling while sync before_send runs in a worker thread closes the session once."""
    db_path = tmp_path / "sync_before_send_cancel.db"
    commit_entered = threading.Event()
    allow_commit_finish = threading.Event()
    before_send_done = threading.Event()
    close_lock = threading.Lock()
    close_count = 0
    thread_errors: list[BaseException] = []
    config = SQLAlchemySyncConfig(
        connection_string=f"sqlite:///{db_path}",
        before_send_handler="autocommit",
    )
    original_before_send = cast("Callable[[Message, Scope], None]", config.before_send_handler)

    def tracked_before_send(message: Message, scope: Scope) -> None:
        try:
            original_before_send(message, scope)
        except BaseException as exc:
            thread_errors.append(exc)
            raise
        finally:
            if message["type"] == "http.response.start":
                before_send_done.set()

    config.before_send_handler = tracked_before_send  # type: ignore[assignment]

    @get("/save", sync_to_thread=True)
    def save(db_session: NamedDependency[Session]) -> dict[str, str]:
        db_session.execute(text("SELECT 1"))
        original_commit = db_session.commit
        original_close = db_session.close

        def blocking_commit() -> None:
            commit_entered.set()
            allow_commit_finish.wait(timeout=5)
            original_commit()

        def tracked_close() -> None:
            nonlocal close_count
            with close_lock:
                close_count += 1
            original_close()

        db_session.commit = blocking_commit  # type: ignore[method-assign]
        db_session.close = tracked_close  # type: ignore[method-assign]
        return {"status": "ok"}

    app = Litestar(route_handlers=[save], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS)
    scope = _http_scope(create_scope, "/save")

    async def receive() -> ReceiveMessage:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_message: Message) -> None:
        return None

    async with app.lifespan():
        request_task = asyncio.create_task(app(scope, receive, send))  # type: ignore[arg-type]
        try:
            assert await asyncio.wait_for(sync_to_thread(commit_entered.wait, 5), timeout=6)
            request_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(request_task, timeout=5)
        finally:
            allow_commit_finish.set()
            if not request_task.done():
                request_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await request_task
            assert await asyncio.wait_for(sync_to_thread(before_send_done.wait, 5), timeout=6)

        assert thread_errors == []
        assert close_count == 1
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        assert config.get_engine().pool.checkedout() == 0


async def test_websocket_exit_without_close_rolls_back_and_closes_session(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
) -> None:
    """Exiting a WebSocket route without sending websocket.close still finalizes its session."""
    db_path = tmp_path / "websocket_exit.db"
    rollback_threads: list[int] = []
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_path}",
        before_send_handler="autocommit",
    )

    @websocket("/ws")
    async def ws_handler(socket: WebSocket[Any, Any, Any], db_session: NamedDependency[AsyncSession]) -> None:
        _ = socket
        event.listen(
            db_session.sync_session, "after_rollback", lambda _s: rollback_threads.append(threading.get_ident())
        )
        await db_session.execute(text("SELECT 1"))

    app = Litestar(route_handlers=[ws_handler], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS)
    scope = create_scope(type="websocket", scheme="ws", path="/ws")
    raw_scope = cast("dict[str, Any]", scope)
    raw_scope["method"] = None
    raw_scope["headers"] = []
    raw_scope["subprotocols"] = []

    async def receive() -> ReceiveMessage:
        return {"type": "websocket.disconnect", "code": 1000}

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async with app.lifespan():
        await asyncio.wait_for(app(scope, receive, send), timeout=5)  # type: ignore[arg-type]

        assert sent == []
        assert len(rollback_threads) == 1
        assert get_aa_scope_state(scope, config.session_scope_key) is None
        assert config.get_engine().pool.checkedout() == 0


async def test_exit_cleanup_handles_mixed_async_and_sync_configs(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
) -> None:
    """Exit cleanup finalizes both async and sync sessions registered on one plugin."""
    async_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'mixed_async.db'}",
        before_send_handler="autocommit",
    )
    sync_config = SQLAlchemySyncConfig(
        connection_string=f"sqlite:///{tmp_path / 'mixed_sync.db'}",
        before_send_handler="autocommit",
        session_dependency_key="sync_session",
        engine_dependency_key="sync_engine",
    )
    stream_started = asyncio.Event()
    async_rollbacks: list[int] = []
    sync_rollback_threads: list[int] = []
    loop_thread_id = threading.get_ident()

    @get("/download")
    async def download(
        db_session: NamedDependency[AsyncSession],
        sync_session: NamedDependency[Session],
    ) -> Stream:
        event.listen(
            db_session.sync_session, "after_rollback", lambda _s: async_rollbacks.append(threading.get_ident())
        )
        event.listen(sync_session, "after_rollback", lambda _s: sync_rollback_threads.append(threading.get_ident()))
        await db_session.execute(text("SELECT 1"))
        await sync_to_thread(sync_session.execute, text("SELECT 1"))
        return _blocking_stream(stream_started)

    app = Litestar(
        route_handlers=[download],
        plugins=[SQLAlchemyInitPlugin(config=[async_config, sync_config])],
        compression_config=CompressionConfig(backend="gzip"),
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    scope = _http_scope(create_scope, "/download", accept_gzip=True)

    async with app.lifespan():
        await _run_asgi(app, scope, disconnect_on=stream_started)

        assert len(async_rollbacks) == 1
        assert len(sync_rollback_threads) == 1
        assert sync_rollback_threads[0] != loop_thread_id
        assert get_aa_scope_state(scope, async_config.session_scope_key) is None
        assert get_aa_scope_state(scope, sync_config.session_scope_key) is None
        assert async_config.get_engine().pool.checkedout() == 0
        assert sync_config.get_engine().pool.checkedout() == 0


async def test_exit_cleanup_continues_after_sync_to_thread_error(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sync_to_thread failure does not skip remaining configs or raise out of cleanup."""
    sync_config = SQLAlchemySyncConfig(
        connection_string=f"sqlite:///{tmp_path / 'err_sync.db'}",
        before_send_handler="autocommit",
        session_dependency_key="sync_session",
        engine_dependency_key="sync_engine",
    )
    async_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'err_async.db'}",
        before_send_handler="autocommit",
    )
    stream_started = asyncio.Event()
    async_rollbacks: list[int] = []
    captured_sync_session: list[Session] = []

    def failing_sync_to_thread(*_args: Any, **_kwargs: Any) -> Any:
        msg = "executor shut down"
        raise RuntimeError(msg)

    @get("/download")
    async def download(
        sync_session: NamedDependency[Session],
        db_session: NamedDependency[AsyncSession],
    ) -> Stream:
        captured_sync_session.append(sync_session)
        event.listen(
            db_session.sync_session, "after_rollback", lambda _s: async_rollbacks.append(threading.get_ident())
        )
        await sync_to_thread(sync_session.execute, text("SELECT 1"))
        await db_session.execute(text("SELECT 1"))
        monkeypatch.setattr(init_plugin_module, "sync_to_thread", failing_sync_to_thread)
        return _blocking_stream(stream_started)

    app = Litestar(
        route_handlers=[download],
        plugins=[SQLAlchemyInitPlugin(config=[sync_config, async_config])],
        compression_config=CompressionConfig(backend="gzip"),
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    scope = _http_scope(create_scope, "/download", accept_gzip=True)

    async with app.lifespan():
        try:
            await _run_asgi(app, scope, disconnect_on=stream_started)
            assert len(async_rollbacks) == 1
            assert async_config.get_engine().pool.checkedout() == 0
            assert get_aa_scope_state(scope, async_config.session_scope_key) is None
        finally:
            if captured_sync_session:
                captured_sync_session[0].close()


async def test_exit_cleanup_closes_second_config_when_first_commit_fails(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
) -> None:
    """When the first config's before_send commit fails, exit cleanup finalizes the second."""
    first_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'first.db'}",
        before_send_handler="autocommit",
    )
    second_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'second.db'}",
        before_send_handler="autocommit",
        session_dependency_key="second_session",
        engine_dependency_key="second_engine",
    )
    second_rollbacks: list[int] = []

    @get("/save")
    async def save(
        db_session: NamedDependency[AsyncSession],
        second_session: NamedDependency[AsyncSession],
    ) -> dict[str, str]:
        await db_session.execute(text("SELECT 1"))
        await second_session.execute(text("SELECT 1"))
        event.listen(
            second_session.sync_session, "after_rollback", lambda _s: second_rollbacks.append(threading.get_ident())
        )

        async def failing_commit() -> None:
            msg = "commit failed"
            raise RuntimeError(msg)

        db_session.commit = failing_commit  # type: ignore[method-assign]
        return {"status": "ok"}

    app = Litestar(
        route_handlers=[save],
        plugins=[SQLAlchemyInitPlugin(config=[first_config, second_config])],
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    scope = _http_scope(create_scope, "/save")

    async with app.lifespan():
        with pytest.raises(LitestarException):
            await _run_asgi(app, scope)

        assert len(second_rollbacks) == 1
        assert first_config.get_engine().pool.checkedout() == 0
        assert second_config.get_engine().pool.checkedout() == 0
        assert get_aa_scope_state(scope, second_config.session_scope_key) is None


@pytest.mark.parametrize(
    ("path", "seed_unrelated", "expected_namespace"),
    [
        ("/no-db", False, None),
        ("/with-db", False, {}),
        ("/no-db", True, {"other_plugin": "keep"}),
    ],
)
async def test_exit_cleanup_skips_allocation_and_cancel_scope_when_no_session_remains(
    tmp_path: Path,
    create_scope: Callable[..., Scope],
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    seed_unrelated: bool,
    expected_namespace: Optional[dict[str, str]],
) -> None:
    """Common-path requests skip creating scope-state dicts and entering CancelScope."""
    cancel_scope_calls = 0

    def tracking_cancel_scope(*args: Any, **kwargs: Any) -> CancelScope:
        nonlocal cancel_scope_calls
        cancel_scope_calls += 1
        return CancelScope(*args, **kwargs)

    monkeypatch.setattr(init_plugin_module, "CancelScope", tracking_cancel_scope)
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'fast_path.db'}",
        before_send_handler="autocommit",
    )

    @get("/no-db")
    async def no_db() -> dict[str, str]:
        return {"ok": "true"}

    @get("/with-db")
    async def with_db(db_session: NamedDependency[AsyncSession]) -> dict[str, str]:
        await db_session.execute(text("SELECT 1"))
        return {"ok": "true"}

    app = Litestar(
        route_handlers=[no_db, with_db], plugins=[SQLAlchemyPlugin(config=config)], **LITESTAR_NO_LOGGING_KWARGS
    )
    scope = _http_scope(create_scope, path)
    if seed_unrelated:
        set_aa_scope_state(scope, "other_plugin", "keep")

    async with app.lifespan():
        sent = await _run_asgi(app, scope)

        assert any(msg["type"] == "http.response.start" and msg["status"] == 200 for msg in sent)
        assert cancel_scope_calls == 0
        assert config.get_engine().pool.checkedout() == 0
        assert _SCOPE_NAMESPACE not in cast("dict[str, Any]", scope)
        scope_state = cast("dict[str, Any]", scope).get("state")
        if expected_namespace is None:
            assert scope_state is None or _SCOPE_NAMESPACE not in scope_state
        else:
            assert isinstance(scope_state, dict)
            assert scope_state[_SCOPE_NAMESPACE] == expected_namespace


@pytest.mark.parametrize("pop", [False, True])
def test_get_aa_scope_state_does_not_mutate_missing_namespace(pop: bool) -> None:
    """Reading or popping from a scope without the namespace returns the default without mutating."""
    scope = cast("Scope", {"type": "http"})
    assert get_aa_scope_state(scope, "missing", default="fallback", pop=pop) == "fallback"
    assert "state" not in cast("dict[str, Any]", scope)
    assert _SCOPE_NAMESPACE not in cast("dict[str, Any]", scope)


def test_delete_aa_scope_state_handles_missing_and_present_keys() -> None:
    """Deleting scope state is a no-op when absent and removes the key when present."""
    scope = cast("Scope", {"type": "http"})
    delete_aa_scope_state(scope, "missing")
    assert "state" not in cast("dict[str, Any]", scope)
    assert _SCOPE_NAMESPACE not in cast("dict[str, Any]", scope)

    set_aa_scope_state(scope, "present", "value")
    assert _SCOPE_NAMESPACE not in cast("dict[str, Any]", scope)
    delete_aa_scope_state(scope, "present")
    assert get_aa_scope_state(scope, "present") is None


def test_request_state_immutable_copy_with_active_session(tmp_path: Path) -> None:
    """ImmutableState deep-copy and immutable_copy succeed while a SQLAlchemy session is open in scope state."""
    config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{tmp_path / 'immutable.db'}")

    @get("/immutable-copy")
    async def immutable_copy_handler(
        request: Request[Any, Any, Any],
        db_session: NamedDependency[AsyncSession],
    ) -> dict[str, Any]:
        request.state.marker = "present"
        await db_session.execute(text("SELECT 1"))
        shallow = request.state.immutable_copy()
        deep = ImmutableState(request.state.dict())
        return {
            "shallow_marker": shallow.marker,
            "deep_marker": deep.marker,
            "has_top_level_key": _SCOPE_NAMESPACE in cast("dict[str, Any]", request.scope),
            "deep_namespace_copy": deep.get(_SCOPE_NAMESPACE),
        }

    app = Litestar(
        route_handlers=[immutable_copy_handler],
        plugins=[SQLAlchemyInitPlugin(config=config)],
        **LITESTAR_NO_LOGGING_KWARGS,
    )
    with TestClient(app) as client:
        response = client.get("/immutable-copy")
        assert response.status_code == 200, response.text
        assert response.json() == {
            "shallow_marker": "present",
            "deep_marker": "present",
            "has_top_level_key": False,
            "deep_namespace_copy": {},
        }


async def test_cleanup_middleware_registration_and_scope_filter() -> None:
    """Plugin skips empty configs, prepends ahead of existing middleware, and ignores lifespan scopes."""
    assert SQLAlchemyInitPlugin(config=[]).on_app_init(AppConfig()).middleware == []

    def existing_middleware(app: ASGIApp) -> ASGIApp:
        return app

    config = SQLAlchemyAsyncConfig()
    app_config = SQLAlchemyInitPlugin(config=config).on_app_init(AppConfig(middleware=[existing_middleware]))
    assert isinstance(app_config.middleware[0], ASGIMiddleware)
    assert isinstance(app_config.middleware[0], init_plugin_module.SQLAlchemySessionCleanupMiddleware)
    assert app_config.middleware[1] is existing_middleware

    async def noop_app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        return None

    async def noop_receive() -> ReceiveMessage:
        return {"type": "http.disconnect"}

    async def noop_send(_message: Message) -> None:
        return None

    lifespan_scope = cast("Scope", {"type": "lifespan"})
    sentinel = object()
    set_aa_scope_state(lifespan_scope, config.session_scope_key, sentinel)
    await app_config.middleware[0](noop_app)(lifespan_scope, noop_receive, noop_send)  # type: ignore[arg-type]
    assert get_aa_scope_state(lifespan_scope, config.session_scope_key) is sentinel


def _http_scope(create_scope: Callable[..., Scope], path: str, *, accept_gzip: bool = False) -> Scope:
    scope = create_scope(path=path)
    headers = [(b"host", b"example.test")]
    if accept_gzip:
        headers.append((b"accept-encoding", b"gzip"))
    cast("dict[str, Any]", scope)["headers"] = headers
    return scope


def _blocking_stream(stream_started: asyncio.Event) -> Stream:
    async def body() -> AsyncIterator[bytes]:
        never = asyncio.Event()
        stream_started.set()
        await never.wait()
        yield b"data"

    return Stream(body())


async def _run_asgi(
    app: Litestar,
    scope: Scope,
    *,
    disconnect_on: Optional[asyncio.Event] = None,
    sent: Optional[list[Message]] = None,
) -> list[Message]:
    messages = sent if sent is not None else []

    async def receive() -> ReceiveMessage:
        if disconnect_on is not None:
            await disconnect_on.wait()
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        messages.append(message)

    await asyncio.wait_for(app(scope, receive, send), timeout=5)  # type: ignore[arg-type]
    return messages

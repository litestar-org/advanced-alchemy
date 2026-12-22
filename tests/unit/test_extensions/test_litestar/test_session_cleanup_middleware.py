from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, Mock

import pytest
from anyio import CancelScope, Event
from anyio.lowlevel import checkpoint
from litestar.config.app import AppConfig
from litestar.middleware import DefineMiddleware

from advanced_alchemy.extensions.litestar import SQLAlchemyAsyncConfig, SQLAlchemyInitPlugin, SQLAlchemySyncConfig
from advanced_alchemy.extensions.litestar._utils import get_aa_scope_state, set_aa_scope_state

if TYPE_CHECKING:
    from litestar.types import Receive, Scope, Send


@pytest.mark.parametrize("async_session", [False, True])
@pytest.mark.parametrize("raises", [False, True])
async def test_plugin_closes_session_when_app_exits_without_a_response(async_session: bool, raises: bool) -> None:
    config = SQLAlchemyAsyncConfig() if async_session else SQLAlchemySyncConfig()
    plugin = SQLAlchemyInitPlugin(config)
    app_config = plugin.on_app_init(AppConfig())
    scope = cast("Scope", {"type": "http"})
    close = AsyncMock() if async_session else Mock()
    session = Mock(close=close)
    error = RuntimeError("route did not complete")

    async def app(scope: "Scope", receive: "Receive", send: "Send") -> None:
        set_aa_scope_state(scope, config.session_scope_key, session)
        if raises:
            raise error

    (middleware,) = app_config.middleware
    assert isinstance(middleware, DefineMiddleware)
    handler = middleware(app)

    if raises:
        with pytest.raises(RuntimeError) as exc_info:
            await handler(scope, AsyncMock(), AsyncMock())
        assert exc_info.value is error
    else:
        await handler(scope, AsyncMock(), AsyncMock())

    close.assert_called_once_with()
    if async_session:
        close.assert_awaited_once_with()
    assert get_aa_scope_state(scope, config.session_scope_key) is None


async def test_plugin_shields_async_session_close_from_cancellation() -> None:
    config = SQLAlchemyAsyncConfig()
    app_config = SQLAlchemyInitPlugin(config).on_app_init(AppConfig())
    scope = cast("Scope", {"type": "http"})

    close_completed = Event()

    async def complete_close() -> None:
        await checkpoint()
        close_completed.set()

    close = AsyncMock(side_effect=complete_close)
    session = Mock(close=close)

    with CancelScope() as cancel_scope:

        async def app(scope: "Scope", receive: "Receive", send: "Send") -> None:
            set_aa_scope_state(scope, config.session_scope_key, session)
            cancel_scope.cancel()
            await checkpoint()

        (middleware,) = app_config.middleware
        assert isinstance(middleware, DefineMiddleware)
        await middleware(app)(scope, AsyncMock(), AsyncMock())

    assert cancel_scope.cancelled_caught
    assert close_completed.is_set()
    close.assert_awaited_once_with()
    assert get_aa_scope_state(scope, config.session_scope_key) is None

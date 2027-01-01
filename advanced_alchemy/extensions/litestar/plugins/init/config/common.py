import logging
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional, Union, cast

from litestar.constants import HTTP_DISCONNECT, HTTP_RESPONSE_START, WEBSOCKET_CLOSE, WEBSOCKET_DISCONNECT

from advanced_alchemy.extensions.litestar._compat import get_litestar_cli_console
from advanced_alchemy.extensions.litestar._utils import get_aa_scope_state, set_aa_scope_state
from advanced_alchemy.routing.context import reset_routing_context

if TYPE_CHECKING:
    from litestar.datastructures import State
    from litestar.types import BeforeMessageSendHookHandler, Scope

__all__ = (
    "SESSION_SCOPE_KEY",
    "SESSION_TERMINUS_ASGI_EVENTS",
    "BeforeSendPreset",
    "build_app_state_items",
    "claim_unique_key",
    "get_or_create_scope_session",
    "log_metadata_creation_error",
    "resolve_before_send_handler",
    "resolve_before_send_preset",
    "validate_autocommit_statuses",
)

BeforeSendPreset = Literal["default", "autocommit", "autocommit_include_redirects"]
SESSION_SCOPE_KEY = "_sqlalchemy_db_session"
"""Session scope key."""
SESSION_TERMINUS_ASGI_EVENTS = {HTTP_RESPONSE_START, HTTP_DISCONNECT, WEBSOCKET_DISCONNECT, WEBSOCKET_CLOSE}
"""ASGI events that terminate a session scope."""


def validate_autocommit_statuses(
    commit_on_redirect: bool,
    extra_commit_statuses: Optional[set[int]],
    extra_rollback_statuses: Optional[set[int]],
) -> tuple[range, set[int], set[int]]:
    """Validate and normalize autocommit status ranges and overrides.

    Args:
        commit_on_redirect: Whether 3xx redirect statuses trigger a commit.
        extra_commit_statuses: Additional status codes that trigger a commit.
        extra_rollback_statuses: Additional status codes that trigger a rollback.

    Raises:
        ValueError: If commit and rollback status overrides overlap.

    Returns:
        A tuple of ``(commit_range, commit_statuses, rollback_statuses)``.
    """
    commit_statuses: set[int] = set() if extra_commit_statuses is None else extra_commit_statuses
    rollback_statuses: set[int] = set() if extra_rollback_statuses is None else extra_rollback_statuses
    if commit_statuses & rollback_statuses:
        msg = "Extra rollback statuses and commit statuses must not share any status codes"
        raise ValueError(msg)
    commit_range = range(200, 400 if commit_on_redirect else 300)
    return commit_range, commit_statuses, rollback_statuses


def resolve_before_send_preset(
    handler: Optional[Union["BeforeMessageSendHookHandler", Literal["autocommit", "autocommit_include_redirects"]]],
) -> Optional[BeforeSendPreset]:
    """Identify whether a configured ``before_send_handler`` is a built-in preset.

    Args:
        handler: User-supplied handler or preset literal.

    Returns:
        The preset identifier, or ``None`` for a custom callable.
    """
    if handler is None:
        return "default"
    if handler == "autocommit":
        return "autocommit"
    if handler == "autocommit_include_redirects":
        return "autocommit_include_redirects"
    return None


def resolve_before_send_handler(
    preset: BeforeSendPreset,
    *,
    session_scope_key: str,
    default_maker: Callable[..., Any],
    autocommit_maker: Callable[..., Any],
) -> Any:
    """Materialize a built-in ``before_send_handler`` bound to ``session_scope_key``.

    Args:
        preset: Built-in preset name.
        session_scope_key: Scope key bound into the handler closure.
        default_maker: Factory for the default close-only handler.
        autocommit_maker: Factory for the autocommit handler.

    Returns:
        The constructed ``BeforeMessageSendHookHandler`` callable.
    """
    if preset == "default":
        return default_maker(session_scope_key=session_scope_key)
    if preset == "autocommit":
        return autocommit_maker(session_scope_key=session_scope_key)
    return autocommit_maker(session_scope_key=session_scope_key, commit_on_redirect=True)


def claim_unique_key(used: set[str], key: str) -> str:
    """Reserve and return a unique key against ``used``, appending ``_1``, ``_2``, ... on collision.

    Args:
        used: Set of keys already claimed for the current application.
        key: Desired base key.

    Returns:
        The unique key added to ``used``.
    """
    candidate = key
    suffix = 1
    while candidate in used:
        candidate = f"{key}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def build_app_state_items(
    *,
    engine_app_state_key: str,
    session_maker_app_state_key: str,
    engine: Any,
    session_maker: Any,
) -> dict[str, Any]:
    """Build the application state entries for an engine and session maker.

    Args:
        engine_app_state_key: Key storing the SQLAlchemy engine in app state.
        session_maker_app_state_key: Key storing the session maker in app state.
        engine: SQLAlchemy engine instance.
        session_maker: Session factory callable.

    Returns:
        Dictionary of state items for ``app.state.update``.
    """
    return {
        engine_app_state_key: engine,
        session_maker_app_state_key: session_maker,
    }


def get_or_create_scope_session(
    state: "State",
    scope: "Scope",
    *,
    session_scope_key: str,
    session_maker_app_state_key: str,
    session_maker_factory: Optional[Callable[[], Callable[[], Any]]] = None,
) -> Any:
    """Return the connection's cached session or create a fresh one with reset routing context.

    Falls back to ``session_maker_factory`` when ``session_maker_app_state_key`` has not been populated
    in application state (for example, when ``manage_lifespan=False``).

    Args:
        state: Application state containing the session maker.
        scope: Current ASGI connection scope.
        session_scope_key: Internal scope key storing the active session.
        session_maker_app_state_key: App state key storing the session maker.
        session_maker_factory: Optional fallback callable returning a session maker.

    Returns:
        The active SQLAlchemy session for the connection.
    """
    session = get_aa_scope_state(scope, session_scope_key)
    if session is None:
        reset_routing_context()
        session_maker = cast("Optional[Callable[[], Any]]", state.get(session_maker_app_state_key))
        if session_maker is None:
            session_maker = (
                cast("Callable[[], Any]", state[session_maker_app_state_key])
                if session_maker_factory is None
                else session_maker_factory()
            )
        session = session_maker()
        set_aa_scope_state(scope, session_scope_key, session)
    return session


def log_metadata_creation_error(logger: logging.Logger, exc: Exception) -> None:
    """Log target metadata creation failures via Rich console when available.

    Args:
        logger: Logger used when Rich console output cannot be imported.
        exc: Exception raised while creating target metadata.
    """
    cli_console = get_litestar_cli_console()
    if cli_console is None:
        logger.error("Could not create target metadata. Reason: %s", exc)
        return
    cli_console.print(f"[bold red] * Could not create target metadata.  Reason: {exc}")

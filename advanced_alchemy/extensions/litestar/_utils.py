from typing import TYPE_CHECKING, Any, Optional, Union, cast

if TYPE_CHECKING:
    from litestar.types import Scope
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

__all__ = (
    "delete_aa_scope_state",
    "get_aa_scope_namespace",
    "get_aa_scope_state",
    "get_async_session_bind",
    "get_closed_session_scope_key",
    "set_aa_scope_state",
)

_SCOPE_NAMESPACE = "_aa_connection_state"
_CLOSED_SESSION_KEY_PREFIX = "__aa_closed__:"


class _ScopeStateNamespace(dict[str, Any]):
    """Internal connection-state mapping that deep-copies to an empty dict.

    Prevents ``ImmutableState(scope["state"])`` and ``request.state.immutable_copy()``
    from failing when ``copy.deepcopy`` encounters open SQLAlchemy sessions.
    """

    __slots__ = ()

    def __deepcopy__(self, memo: dict[int, Any]) -> dict[str, Any]:
        return {}


def get_closed_session_scope_key(session_scope_key: str) -> str:
    """Return the internal scope-state key used to watch a closed session for post-header reuse.

    Args:
        session_scope_key: The active session scope key.

    Returns:
        The corresponding closed-session tracking key.
    """
    return f"{_CLOSED_SESSION_KEY_PREFIX}{session_scope_key}"


def get_async_session_bind(session: "AsyncSession") -> "Optional[Union[AsyncEngine, AsyncConnection]]":
    """Return the engine or connection an async session is bound to, if any.

    SQLAlchemy 2.0 annotates ``AsyncSession.bind`` as always present while 2.1 annotates it as
    optional. Reading it through this function gives callers one optional type on both.

    Args:
        session: The async session to inspect.

    Returns:
        The bound engine or connection, or ``None`` when the session is unbound.
    """
    return session.bind


def get_aa_scope_namespace(scope: "Scope") -> "Optional[dict[str, Any]]":
    """Return the internal scope-state mapping when present without creating it.

    Args:
        scope: The connection scope.

    Returns:
        The internal scope-state mapping, or ``None`` if absent.
    """
    state: Any = cast("dict[str, Any]", scope).get("state")
    if not isinstance(state, dict):
        return None
    namespace: Any = cast("dict[str, Any]", state).get(_SCOPE_NAMESPACE)
    return cast("Optional[dict[str, Any]]", namespace) if isinstance(namespace, dict) else None


def get_aa_scope_state(scope: "Scope", key: str, default: Any = None, pop: bool = False) -> Any:
    """Get an internal value from connection scope state without creating missing state.

    Args:
        scope: The connection scope.
        key: Key to get from the internal namespace in scope state.
        default: Default value to return when the namespace or key is absent.
        pop: Whether to remove and return the value from the namespace.

    Returns:
        Value mapped to ``key`` in the internal connection scope namespace, or ``default``.
    """
    namespace = get_aa_scope_namespace(scope)
    if not namespace:
        return default
    return namespace.pop(key, default) if pop else namespace.get(key, default)


def set_aa_scope_state(scope: "Scope", key: str, value: Any) -> None:
    """Set an internal value in connection scope state.

    Args:
        scope: The connection scope.
        key: Key to set under internal namespace in scope state.
        value: Value for key.
    """
    state = cast("dict[str, Any]", cast("dict[str, Any]", scope).setdefault("state", {}))
    namespace = state.get(_SCOPE_NAMESPACE)
    if not isinstance(namespace, dict):
        namespace = _ScopeStateNamespace()
        state[_SCOPE_NAMESPACE] = namespace
    namespace[key] = value


def delete_aa_scope_state(scope: "Scope", key: str) -> None:
    """Delete an internal value from connection scope state without creating missing state.

    Args:
        scope: The connection scope.
        key: Key to delete from the internal namespace in scope state.
    """
    namespace = get_aa_scope_namespace(scope)
    if namespace is not None:
        namespace.pop(key, None)

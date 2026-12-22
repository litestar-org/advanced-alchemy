from typing import TYPE_CHECKING, Any, Optional, Union, cast

if TYPE_CHECKING:
    from litestar.types import Scope
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

__all__ = (
    "delete_aa_scope_state",
    "get_aa_scope_namespace",
    "get_aa_scope_state",
    "get_async_session_bind",
    "set_aa_scope_state",
)

_SCOPE_NAMESPACE = "_aa_connection_state"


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
    return cast("Optional[dict[str, Any]]", cast("dict[str, Any]", scope).get(_SCOPE_NAMESPACE))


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
    scope.setdefault(_SCOPE_NAMESPACE, {})[key] = value  # type: ignore[misc]


def delete_aa_scope_state(scope: "Scope", key: str) -> None:
    """Delete an internal value from connection scope state.

    Args:
        scope: The connection scope.
        key: Key to set under internal namespace in scope state.
    """
    del scope.setdefault(_SCOPE_NAMESPACE, {})[key]  # type: ignore[misc]

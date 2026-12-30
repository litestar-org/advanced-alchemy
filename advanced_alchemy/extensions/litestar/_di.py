"""Feature-detected dependency injection helpers for Litestar 2.x and 3.0."""

import functools
import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Optional, Union, cast

from litestar import di as _litestar_di
from litestar.di import Dependency, Provide

from advanced_alchemy.exceptions import ImproperConfigurationError

_Provider: Optional[type[Any]] = getattr(_litestar_di, "Provider", None)
HAS_LITESTAR_PROVIDER: bool = _Provider is not None
TypeDependency: Any = getattr(_litestar_di, "TypeDependency", None)

if TYPE_CHECKING:
    DependencyProvider = Union[Provide, Any]
else:
    DependencyProvider = Union[_Provider, Provide] if _Provider is not None else Provide

__all__ = (
    "HAS_LITESTAR_PROVIDER",
    "DependencyProvider",
    "TypeDependency",
    "create_dependency_provider",
    "create_type_alias_provider",
    "get_provider_callable",
)


def _omits_sync_to_thread(fn: Any) -> bool:
    target: Any = fn
    while isinstance(target, functools.partial):
        target = target.func
    if isinstance(target, type):
        return False
    target_type: type[Any] = type(target)  # pyright: ignore[reportUnknownVariableType]
    call = target if inspect.isroutine(target) else getattr(target_type, "__call__", None)  # noqa: B004
    return inspect.iscoroutinefunction(call) or inspect.isasyncgenfunction(call) or inspect.isgeneratorfunction(call)


def create_dependency_provider(
    fn: Callable[..., Any],
    *,
    key: Union[str, type[Any]],
    sync_to_thread: Optional[bool] = None,
    use_cache: bool = False,
    scope: Optional[str] = None,
) -> DependencyProvider:
    """Build a native Litestar 3.0 ``Provider`` or Litestar 2.x ``Provide``.

    Omits ``sync_to_thread`` for async functions, async generators, and sync
    generators so Litestar 3.0 does not raise ``DIRegistrationError`` and
    Litestar 2.x does not emit ``LitestarWarning``.

    Args:
        fn: Dependency factory callable.
        key: Registration key used on Litestar 3.0 ``Provider``.
        sync_to_thread: Explicit worker-thread flag for synchronous callables.
        use_cache: Legacy Litestar 2.x cache flag mapped to ``scope="app"`` on
            Litestar 3.0 when ``scope`` is omitted.
        scope: Explicit Litestar 3.0 provider scope.

    Returns:
        A ``Provider`` instance on Litestar 3.0 or a ``Provide`` instance on
        Litestar 2.x.
    """
    effective_sync_to_thread = None if _omits_sync_to_thread(fn) else sync_to_thread
    if _Provider is not None:
        effective_scope = scope if scope is not None else ("app" if use_cache else "handler")
        return _Provider(
            fn,
            key=key,
            scope=effective_scope,
            sync_to_thread=effective_sync_to_thread,
        )
    if effective_sync_to_thread is None:
        return Provide(fn, use_cache=use_cache)
    return Provide(fn, use_cache=use_cache, sync_to_thread=effective_sync_to_thread)


def create_type_alias_provider(
    named_key: str,
    target_type: type[Any],
    *,
    scope: str = "handler",
) -> DependencyProvider:
    """Build a Litestar 3.0 type-keyed alias forwarding from a named provider.

    Args:
        named_key: Named dependency key to forward from.
        target_type: Type key to register the alias under.
        scope: Provider scope for the alias binding.

    Raises:
        ImproperConfigurationError: When called on Litestar 2.x without
            ``litestar.di.Provider``.

    Returns:
        A ``Provider`` keyed by ``target_type`` that resolves ``named_key``.
    """
    if _Provider is None:
        msg = "Type alias providers require Litestar 3.0+ with litestar.di.Provider."
        raise ImproperConfigurationError(msg)

    dependency_marker = Dependency(key=named_key)  # type: ignore[call-arg]
    dependency_annotation = cast("Any", Annotated)[target_type, dependency_marker]

    def _forward_dependency(dependency: Any) -> Any:
        return dependency

    _forward_dependency.__name__ = f"provide_{target_type.__name__}"
    _forward_dependency.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        parameters=[
            inspect.Parameter(
                name="dependency",
                kind=inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=dependency_annotation,
            )
        ],
        return_annotation=target_type,
    )
    _forward_dependency.__annotations__ = {
        "dependency": dependency_annotation,
        "return": target_type,
    }
    return _Provider(
        _forward_dependency,
        key=target_type,
        scope=scope,
        sync_to_thread=False,
    )


def get_provider_callable(provider: Any) -> Callable[..., Any]:
    """Return the underlying factory callable from a ``Provider`` or ``Provide``.

    Args:
        provider: A Litestar 3.0 ``Provider`` or Litestar 2.x ``Provide``.

    Returns:
        The wrapped factory callable.
    """
    if _Provider is not None and isinstance(provider, _Provider):
        return cast("Callable[..., Any]", provider.fn)
    return cast("Callable[..., Any]", provider.dependency)

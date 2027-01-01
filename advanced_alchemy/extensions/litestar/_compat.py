"""Feature-detected compatibility helpers for Litestar 2.x and 3.0."""

import functools
import importlib
import inspect
import keyword
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Annotated, Any, Optional, Union, cast

from litestar import di as _litestar_di
from litestar.di import NamedDependency

from advanced_alchemy.exceptions import ImproperConfigurationError

try:
    _constraints_module = importlib.import_module("litestar.middleware.constraints")
except ImportError:
    _MiddlewareConstraints: Optional[type[Any]] = None
else:
    _MiddlewareConstraints = getattr(_constraints_module, "MiddlewareConstraints", None)

_Provider: Optional[type[Any]] = getattr(_litestar_di, "Provider", None)
HAS_LITESTAR_PROVIDER: bool = _Provider is not None
TypeDependency: Any = getattr(_litestar_di, "TypeDependency", None)
_Provide: Optional[type[Any]] = None if _Provider is not None else getattr(_litestar_di, "Provide", None)
_dependency_marker_factory: Callable[..., Any] = _litestar_di.Dependency

if TYPE_CHECKING:
    from litestar.config.app import AppConfig
    from litestar.di import Provide

    DependencyProvider = Union[Provide, Any]
else:
    DependencyProvider = _Provider if _Provider is not None else _Provide

__all__ = (
    "HAS_LITESTAR_PROVIDER",
    "DependencyProvider",
    "TypeDependency",
    "build_cleanup_middleware_constraints",
    "create_dependency_provider",
    "create_type_alias_provider",
    "get_litestar_cli_console",
    "get_litestar_cli_group",
    "get_provider_callable",
    "resolve_app_scope",
    "resolve_handler_scope",
)


def resolve_app_scope(app_config: "Optional[AppConfig]" = None) -> str:
    """Resolve the app-lifetime DI scope for ``State``-dependent providers.

    Prefers ``"app"`` whenever ``"app"`` is present in ``app_config.dependency_scopes``
    so providers depending on Litestar's ``"app"``-scoped ``State`` do not raise
    ``CaptiveDependencyError`` when an outer custom scope precedes ``"app"``. Falls
    back to ``dependency_scopes[0]`` when ``"app"`` is absent, or ``"app"`` when
    ``dependency_scopes`` is unset or empty.

    Args:
        app_config: Optional Litestar application configuration.

    Returns:
        The resolved app-lifetime scope name.
    """
    scopes: Optional[Sequence[str]] = getattr(app_config, "dependency_scopes", None) if app_config is not None else None
    if not scopes:
        return "app"
    if "app" in scopes:
        return "app"
    return str(scopes[0])


def resolve_handler_scope(app_config: "Optional[AppConfig]" = None) -> str:
    """Resolve the innermost handler DI scope from ``app_config.dependency_scopes``.

    Args:
        app_config: Optional Litestar application configuration.

    Returns:
        The resolved handler scope name.
    """
    scopes: Optional[Sequence[str]] = getattr(app_config, "dependency_scopes", None) if app_config is not None else None
    if not scopes:
        return "handler"
    return str(scopes[-1])


def create_dependency_provider(
    fn: Callable[..., Any],
    *,
    key: Union[str, type[Any]],
    sync_to_thread: Optional[bool] = None,
    use_cache: bool = False,
    scope: Optional[str] = None,
    dependency_scopes: Optional[Sequence[str]] = None,
) -> DependencyProvider:
    """Build a native Litestar 3.0 ``Provider`` or Litestar 2.x ``Provide``.

    Omits ``sync_to_thread`` for async functions, async generators, and sync
    generators so Litestar 3.0 does not raise ``DIRegistrationError`` and
    Litestar 2.x does not emit ``LitestarWarning``.

    Args:
        fn: Dependency factory callable.
        key: Registration key used on Litestar 3.0 ``Provider``.
        sync_to_thread: Explicit worker-thread flag for synchronous callables.
        use_cache: Legacy Litestar 2.x cache flag mapped to the app scope on
            Litestar 3.0 when ``scope`` is omitted.
        scope: Explicit Litestar 3.0 provider scope.
        dependency_scopes: Optional Litestar 3.0 ``AppConfig.dependency_scopes`` chain.

    Returns:
        A ``Provider`` instance on Litestar 3.0 or a ``Provide`` instance on
        Litestar 2.x.
    """
    effective_sync_to_thread = None if _omits_sync_to_thread(fn) else sync_to_thread
    if _Provider is not None:
        if scope is not None:
            effective_scope = scope
        elif use_cache:
            if dependency_scopes:
                effective_scope = "app" if "app" in dependency_scopes else str(dependency_scopes[0])
            else:
                effective_scope = "app"
        else:
            effective_scope = str(dependency_scopes[-1]) if dependency_scopes else "handler"
        return _Provider(
            fn,
            key=key,
            scope=effective_scope,
            sync_to_thread=effective_sync_to_thread,
        )
    if _Provide is None:
        msg = "Litestar dependency provider class is unavailable."
        raise ImproperConfigurationError(msg)
    if effective_sync_to_thread is None:
        return _Provide(fn, use_cache=use_cache)
    return _Provide(fn, use_cache=use_cache, sync_to_thread=effective_sync_to_thread)


def create_type_alias_provider(
    named_key: str,
    target_type: type[Any],
    *,
    scope: str = "handler",
) -> DependencyProvider:
    """Build a Litestar 3.0 type-keyed alias forwarding from a named provider.

    Uses ``NamedDependency[target_type]`` when ``named_key`` is a valid non-keyword
    Python identifier, and falls back to ``litestar.di.Dependency(key=named_key)``
    for non-identifier keys such as ``"my-service"``.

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

    if named_key.isidentifier() and not keyword.iskeyword(named_key):
        param_name = named_key
        dependency_annotation: Any = cast("Any", NamedDependency)[target_type]
    else:
        param_name = "dependency"
        dependency_marker = _dependency_marker_factory(key=named_key)
        dependency_annotation = cast("Any", Annotated)[target_type, dependency_marker]

    def _forward_dependency(*args: Any, **kwargs: Any) -> Any:
        return args[0] if args else kwargs[param_name]

    _forward_dependency.__name__ = f"provide_{target_type.__name__}"
    _forward_dependency.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        parameters=[
            inspect.Parameter(
                name=param_name,
                kind=inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=dependency_annotation,
            )
        ],
        return_annotation=target_type,
    )
    _forward_dependency.__annotations__ = {
        param_name: dependency_annotation,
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


def build_cleanup_middleware_constraints() -> Any:
    """Build ``MiddlewareConstraints`` for session cleanup on Litestar 3.0+.

    Orders session cleanup before ``CompressionMiddleware`` without declaring
    ``apply_first()``, so applications using ``SessionAuth`` or multiple plugins
    inserting at index ``0`` do not raise constraint violations.

    Returns:
        A configured ``MiddlewareConstraints`` instance on Litestar 3.0+, or
        ``None`` on Litestar 2.x.
    """
    if _MiddlewareConstraints is None:
        return None
    return _MiddlewareConstraints().apply_before(
        "litestar.middleware.compression.CompressionMiddleware",
        ignore_import_error=True,
    )


def get_litestar_cli_group() -> Any:
    """Resolve ``LitestarGroup`` from public ``litestar.cli`` before falling back to ``_utils``.

    Returns:
        The ``LitestarGroup`` Click group subclass.
    """
    litestar_cli = importlib.import_module("litestar.cli")
    group_cls: Any = getattr(litestar_cli, "LitestarGroup", None)
    if group_cls is not None:
        return group_cls

    from litestar.cli._utils import LitestarGroup  # pyright: ignore[reportPrivateImportUsage]

    return LitestarGroup


def get_litestar_cli_console() -> Any:
    """Resolve a Rich console without importing ``litestar.cli._utils``.

    Tries public ``litestar.cli.console`` first, then falls back to
    ``rich.get_console()``, returning ``None`` when neither is installed.

    Returns:
        A Rich console instance if available, otherwise ``None``.
    """
    try:
        litestar_cli = importlib.import_module("litestar.cli")
    except ImportError:
        litestar_cli = None
    if litestar_cli is not None:
        cli_console: Any = getattr(litestar_cli, "console", None)
        if cli_console is not None:
            return cli_console

    try:
        rich_mod = importlib.import_module("rich")
    except ImportError:
        return None
    get_console_fn: Optional[Callable[[], Any]] = getattr(rich_mod, "get_console", None)
    return get_console_fn() if get_console_fn is not None else None


def _omits_sync_to_thread(fn: Any) -> bool:
    target: Any = fn
    while isinstance(target, functools.partial):
        target = target.func
    if isinstance(target, type):
        return False
    target_type: type[Any] = type(target)  # pyright: ignore[reportUnknownVariableType]
    call = target if inspect.isroutine(target) else getattr(target_type, "__call__", None)  # noqa: B004
    return inspect.iscoroutinefunction(call) or inspect.isasyncgenfunction(call) or inspect.isgeneratorfunction(call)

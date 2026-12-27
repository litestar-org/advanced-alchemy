"""Internal typing helpers for file_object, handling optional Pydantic integration."""

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from advanced_alchemy.typing import PYDANTIC_INSTALLED


@runtime_checkable
class _GetCoreSchemaHandlerStub(Protocol):
    """Placeholder for Pydantic's GetCoreSchemaHandler."""

    def __call__(self, source_type: Any) -> Any: ...

    def __getattr__(self, item: str) -> Any:
        return Any


class CoreSchemaModulePlaceholder:
    """Placeholder for pydantic_core.core_schema module."""

    CoreSchema = Any

    def __getattr__(self, name: str) -> Any:
        """Return a dummy function or type for any requested attribute."""

        def dummy_schema_func(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
            return Any

        return dummy_schema_func


if TYPE_CHECKING:
    try:
        from pydantic import GetCoreSchemaHandler  # pyright: ignore[reportMissingImports]
        from pydantic_core import core_schema  # pyright: ignore[reportMissingImports]
    except ImportError:
        GetCoreSchemaHandler = _GetCoreSchemaHandlerStub  # type: ignore[misc,assignment]
        core_schema = CoreSchemaModulePlaceholder()  # type: ignore[assignment]
else:

    def __getattr__(name: str) -> Any:
        if name == "GetCoreSchemaHandler":
            if PYDANTIC_INSTALLED:
                try:
                    from pydantic import GetCoreSchemaHandler as RealGetCoreSchemaHandler
                except ImportError:
                    pass
                else:
                    globals()[name] = RealGetCoreSchemaHandler
                    return RealGetCoreSchemaHandler
            globals()[name] = _GetCoreSchemaHandlerStub
            return _GetCoreSchemaHandlerStub
        if name == "core_schema":
            if PYDANTIC_INSTALLED:
                try:
                    from pydantic_core import core_schema as _real_core_schema
                except ImportError:
                    pass
                else:
                    globals()[name] = _real_core_schema
                    return _real_core_schema
            placeholder = CoreSchemaModulePlaceholder()
            globals()[name] = placeholder
            return placeholder
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)

    def __dir__() -> list[str]:
        return sorted({*globals(), *__all__})


__all__ = ("PYDANTIC_INSTALLED", "GetCoreSchemaHandler", "core_schema")

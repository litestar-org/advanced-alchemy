import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from advanced_alchemy import (
        alembic,
        base,
        cli,
        config,
        exceptions,
        extensions,
        filters,
        mixins,
        operations,
        repository,
        routing,
        service,
        types,
        typing,
        utils,
    )
    from advanced_alchemy.utils.serialization import decode_json, encode_json

__all__ = (
    "alembic",
    "base",
    "cli",
    "config",
    "decode_json",
    "encode_json",
    "exceptions",
    "extensions",
    "filters",
    "mixins",
    "operations",
    "repository",
    "routing",
    "service",
    "types",
    "typing",
    "utils",
)

_LAZY_ATTRS: "dict[str, str]" = {
    "decode_json": "advanced_alchemy.utils.serialization",
    "encode_json": "advanced_alchemy.utils.serialization",
}
_LAZY_SUBMODULES: "frozenset[str]" = (frozenset(__all__) - _LAZY_ATTRS.keys()) | frozenset({"_listeners", "_typing"})

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        if name in _LAZY_SUBMODULES:
            module = importlib.import_module(f"{__name__}.{name}")
            globals()[name] = module
            return module
        module_path = _LAZY_ATTRS.get(name)
        if module_path is not None:
            module = importlib.import_module(module_path)
            value = getattr(module, name)
            globals()[name] = value
            return value
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)


def __dir__() -> "list[str]":
    return sorted(set(globals()) | set(__all__))

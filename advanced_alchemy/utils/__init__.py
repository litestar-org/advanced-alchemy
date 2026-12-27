"""Utility helpers for Advanced Alchemy with lazy submodule loading."""

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from advanced_alchemy.utils import (
        cli_tools,
        dataclass,
        dependencies,
        deprecation,
        fixtures,
        module_loader,
        portals,
        serialization,
        singleton,
        sync_tools,
        text,
    )

__all__ = (
    "cli_tools",
    "dataclass",
    "dependencies",
    "deprecation",
    "fixtures",
    "module_loader",
    "portals",
    "serialization",
    "singleton",
    "sync_tools",
    "text",
)

_LAZY_SUBMODULES: "frozenset[str]" = frozenset(__all__)

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        if name in _LAZY_SUBMODULES:
            module = importlib.import_module(f"{__name__}.{name}")
            globals()[name] = module
            return module
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)


def __dir__() -> "list[str]":
    return sorted(set(globals()) | set(__all__))

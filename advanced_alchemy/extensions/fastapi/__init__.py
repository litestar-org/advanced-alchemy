"""FastAPI extension for Advanced Alchemy.

This module provides FastAPI integration for Advanced Alchemy, including session management,
database migrations, and service utilities.

"""

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from advanced_alchemy import base, exceptions, filters, mixins, operations, repository, service, types, utils
    from advanced_alchemy.alembic.commands import AlembicCommands
    from advanced_alchemy.config import AlembicAsyncConfig, AlembicSyncConfig, AsyncSessionConfig, SyncSessionConfig
    from advanced_alchemy.extensions.fastapi import providers
    from advanced_alchemy.extensions.fastapi.cli import get_database_migration_plugin
    from advanced_alchemy.extensions.fastapi.config import EngineConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
    from advanced_alchemy.extensions.fastapi.extension import AdvancedAlchemy, assign_cli_group

__all__ = (
    "AdvancedAlchemy",
    "AlembicAsyncConfig",
    "AlembicCommands",
    "AlembicSyncConfig",
    "AsyncSessionConfig",
    "EngineConfig",
    "SQLAlchemyAsyncConfig",
    "SQLAlchemySyncConfig",
    "SyncSessionConfig",
    "assign_cli_group",
    "base",
    "exceptions",
    "filters",
    "get_database_migration_plugin",
    "mixins",
    "operations",
    "providers",
    "repository",
    "service",
    "types",
    "utils",
)

_LAZY_SUBMODULES: "dict[str, str]" = {
    "base": "advanced_alchemy.base",
    "cli": f"{__name__}.cli",
    "config": f"{__name__}.config",
    "exceptions": "advanced_alchemy.exceptions",
    "extension": f"{__name__}.extension",
    "filters": "advanced_alchemy.filters",
    "mixins": "advanced_alchemy.mixins",
    "operations": "advanced_alchemy.operations",
    "providers": f"{__name__}.providers",
    "repository": "advanced_alchemy.repository",
    "service": "advanced_alchemy.service",
    "types": "advanced_alchemy.types",
    "utils": "advanced_alchemy.utils",
}

_LAZY_ATTRS: "dict[str, str]" = {
    "AdvancedAlchemy": "advanced_alchemy.extensions.fastapi.extension",
    "AlembicAsyncConfig": "advanced_alchemy.config",
    "AlembicCommands": "advanced_alchemy.alembic.commands",
    "AlembicSyncConfig": "advanced_alchemy.config",
    "AsyncSessionConfig": "advanced_alchemy.config",
    "EngineConfig": "advanced_alchemy.extensions.fastapi.config",
    "SQLAlchemyAsyncConfig": "advanced_alchemy.extensions.fastapi.config",
    "SQLAlchemySyncConfig": "advanced_alchemy.extensions.fastapi.config",
    "SyncSessionConfig": "advanced_alchemy.config",
    "assign_cli_group": "advanced_alchemy.extensions.fastapi.extension",
    "get_database_migration_plugin": "advanced_alchemy.extensions.fastapi.cli",
}


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        submodule_path = _LAZY_SUBMODULES.get(name)
        if submodule_path is not None:
            module = importlib.import_module(submodule_path)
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

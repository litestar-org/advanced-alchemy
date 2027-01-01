from contextlib import suppress
from typing import TYPE_CHECKING

from advanced_alchemy.exceptions import MissingDependencyError

if TYPE_CHECKING:
    import click
    from litestar import Litestar

    from advanced_alchemy.extensions.litestar.plugins import SQLAlchemyInitPlugin

    database_group: click.Group

__all__ = (
    "database_group",
    "get_database_migration_plugin",
)


def get_database_migration_plugin(app: "Litestar") -> "SQLAlchemyInitPlugin":
    """Retrieve a database migration plugin from the Litestar application's plugins.

    Args:
        app: The Litestar application

    Returns:
        The database migration plugin

    Raises:
        ImproperConfigurationError: If the database migration plugin is not found
    """
    from advanced_alchemy.exceptions import ImproperConfigurationError
    from advanced_alchemy.extensions.litestar.plugins import SQLAlchemyInitPlugin

    with suppress(KeyError):
        return app.plugins.get(SQLAlchemyInitPlugin)
    msg = "Failed to initialize database migrations. The required plugin (SQLAlchemyPlugin or SQLAlchemyInitPlugin) is missing."
    raise ImproperConfigurationError(msg)


def _build_database_group() -> "click.Group":
    """Construct the Litestar CLI database command group on demand."""
    from advanced_alchemy.cli import add_migration_commands
    from advanced_alchemy.extensions.litestar._compat import get_litestar_cli_group
    from advanced_alchemy.utils.cli_tools import group

    try:
        litestar_group_cls = get_litestar_cli_group()
    except ModuleNotFoundError as exc:
        missing_root = exc.name.split(".", 1)[0] if exc.name else None
        if missing_root == "click":
            raise MissingDependencyError(package="click", install_package="cli") from exc
        if missing_root is not None and missing_root not in {"litestar", "advanced_alchemy"}:
            from litestar.exceptions import MissingDependencyException

            raise MissingDependencyException(package=missing_root.replace("_", "-"), extra="cli") from exc
        raise

    @group(cls=litestar_group_cls, name="database", aliases=["db"])  # pyright: ignore[reportArgumentType]
    def database_group(ctx: "click.Context") -> None:
        """Manage SQLAlchemy database components."""
        ctx.obj = {"app": ctx.obj, "configs": get_database_migration_plugin(ctx.obj.app).config}

    add_migration_commands(database_group)
    return database_group


if not TYPE_CHECKING:

    def __getattr__(attr_name: str) -> object:
        """Lazily construct the Click database group on first access."""
        if attr_name == "database_group":
            db_group = _build_database_group()
            globals()["database_group"] = db_group
            return db_group
        msg = f"module {__name__!r} has no attribute {attr_name!r}"
        raise AttributeError(msg)


def __dir__() -> list[str]:
    """Return module attributes including the lazily constructed database group."""
    return sorted(set(globals()).union(__all__))

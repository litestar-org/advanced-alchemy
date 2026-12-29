import contextlib
import importlib
import inspect
import sys
from typing import TYPE_CHECKING, Any, Final, Optional, TextIO, Union

from alembic.config import Config as _AlembicCommandConfig
from alembic.ddl.impl import DefaultImpl
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from typing_extensions import ParamSpec, TypeVar

from advanced_alchemy.config.asyncio import SQLAlchemyAsyncConfig
from advanced_alchemy.exceptions import ImproperConfigurationError
from alembic import command as migration_command

if TYPE_CHECKING:
    import os
    from argparse import Namespace
    from collections.abc import Callable, Mapping
    from pathlib import Path
    from types import TracebackType

    from alembic.runtime.environment import ProcessRevisionDirectiveFn
    from alembic.script.base import Script

    from advanced_alchemy.config.sync import SQLAlchemySyncConfig

__all__ = (
    "AlembicCommandConfig",
    "AlembicCommands",
    "AlembicConnectionContext",
    "AlembicDuckDBImpl",
    "AlembicSpannerImpl",
    "AsyncAlembicCommands",
)

_UNSET: Final[object] = object()
_P = ParamSpec("_P")
_R = TypeVar("_R")


class AlembicSpannerImpl(DefaultImpl):
    """Alembic implementation for Spanner."""

    __dialect__ = "spanner+spanner"


class AlembicDuckDBImpl(DefaultImpl):
    """Alembic implementation for DuckDB."""

    __dialect__ = "duckdb"


class AlembicCommandConfig(_AlembicCommandConfig):
    def __init__(
        self,
        engine: "Union[Engine, AsyncEngine]",
        version_table_name: str,
        bind_key: "Optional[str]" = None,
        file_: "Union[str, os.PathLike[str], None]" = None,
        toml_file: "Union[str, os.PathLike[str], None]" = None,
        ini_section: str = "alembic",
        output_buffer: "Optional[TextIO]" = None,
        stdout: "TextIO" = sys.stdout,
        cmd_opts: "Optional[Namespace]" = None,
        config_args: "Optional[Mapping[str, Any]]" = None,
        attributes: "Optional[dict[str, Any]]" = None,
        template_directory: "Optional[Path]" = None,
        version_table_schema: "Optional[str]" = None,
        render_as_batch: bool = True,
        compare_type: bool = False,
        user_module_prefix: "Optional[str]" = "sa.",
    ) -> None:
        """Initialize the AlembicCommandConfig.

        Args:
            engine (sqlalchemy.engine.Engine | sqlalchemy.ext.asyncio.AsyncEngine): The SQLAlchemy engine instance.
            version_table_name (str): The name of the version table.
            bind_key (str | None): The bind key for the metadata.
            file_ (str | os.PathLike[str] | None): The file path for the alembic .ini configuration.
            toml_file (str | os.PathLike[str] | None): The file path for the alembic pyproject.toml configuration.
            ini_section (str): The ini section name.
            output_buffer (typing.TextIO | None): The output buffer for alembic commands.
            stdout (typing.TextIO): The standard output stream.
            cmd_opts (argparse.Namespace | None): Command line options.
            config_args (typing.Mapping[str, typing.Any] | None): Additional configuration arguments.
            attributes (dict[str, typing.Any] | None): Additional attributes for the configuration.
            template_directory (pathlib.Path | None): The directory for alembic templates.
            version_table_schema (str | None): The schema for the version table.
            render_as_batch (bool): Whether to render migrations as batch.
            compare_type (bool): Whether to compare types during migrations.
            user_module_prefix (str | None): The prefix for user modules.
        """
        self.template_directory = template_directory
        self.bind_key = bind_key
        self.version_table_name = version_table_name
        self.version_table_pk = engine.dialect.name != "spanner+spanner"
        self.version_table_schema = version_table_schema
        self.render_as_batch = render_as_batch
        self.user_module_prefix = user_module_prefix
        self.compare_type = compare_type
        self.engine = engine
        self.db_url = engine.url.render_as_string(hide_password=False)
        if engine.dialect.name == "postgresql":
            with contextlib.suppress(ModuleNotFoundError):
                importlib.import_module("alembic_postgresql_enum")

        _config_args = {} if config_args is None else dict(config_args)

        super_init_kwargs: dict[str, Any] = {
            "file_": file_,
            "ini_section": ini_section,
            "output_buffer": output_buffer,
            "stdout": stdout,
            "cmd_opts": cmd_opts,
            "config_args": _config_args,
            "attributes": attributes,
        }

        parent_init_sig = inspect.signature(super().__init__)
        if "toml_file" in parent_init_sig.parameters:
            super_init_kwargs["toml_file"] = toml_file
        elif toml_file is not None:
            msg = (
                "The 'toml_file' parameter is not supported by your current Alembic version. "
                "Please upgrade Alembic to 1.16.0 or later to use this feature, "
                "or remove the 'toml_file' argument from AlembicCommandConfig."
            )
            raise ImproperConfigurationError(msg)

        super().__init__(**super_init_kwargs)

    def get_template_directory(self) -> str:
        """Return the directory where Alembic setup templates are found.

        This method is used by the alembic ``init`` and ``list_templates``
        commands.

        """
        if self.template_directory is not None:
            return str(self.template_directory)
        return super().get_template_directory()


class AlembicCommands:
    """Programmatic wrapper around Alembic migration commands.

    Uses the engine from ``sqlalchemy_config.get_engine()`` without disposing
    caller-owned engines when running against the bundled ``env.py`` templates.
    Use :meth:`use_connection` to share an active SQLAlchemy connection or run
    migrations inside an active asyncio event loop with automatic cleanup of
    ``config.attributes["connection"]``.
    """

    def __init__(self, sqlalchemy_config: "Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]") -> None:
        """Initialize the AlembicCommands.

        Args:
            sqlalchemy_config (SQLAlchemyAsyncConfig | SQLAlchemySyncConfig): The SQLAlchemy configuration.
        """
        self.sqlalchemy_config = sqlalchemy_config
        self.config = self._get_alembic_command_config()

    def use_connection(
        self,
        connection: "Optional[Union[Connection, AsyncConnection]]" = None,
    ) -> "AlembicConnectionContext":
        """Bind a shared connection for programmatic Alembic commands.

        Supports both synchronous (``with``) and asynchronous (``async with``)
        usage. When ``connection`` is omitted, opens a connection from
        ``self.config.engine``, commits any uncommitted transaction on normal
        exit (for example after read-only commands such as ``current()``
        trigger SQLAlchemy 2.0 autobegin before ``upgrade()``), and closes the
        connection on exit without disposing the engine. When ``connection`` is
        supplied, borrows it without committing, rolling back, or closing it.

        In both modes, ``self.config.attributes["connection"]`` is restored to
        its previous value (or removed if unset) on exit, including when an
        exception is raised.

        Example:
            Sync and async usage::

                with alembic_commands.use_connection() as cmds:
                    cmds.upgrade("head")

                async with alembic_commands.use_connection() as cmds:
                    await cmds.upgrade("head")

        Args:
            connection: Optional active :class:`~sqlalchemy.engine.Connection`
                or :class:`~sqlalchemy.ext.asyncio.AsyncConnection` to share.

        Returns:
            A sync and async context manager yielding :class:`AlembicCommands`
            for ``with`` or :class:`AsyncAlembicCommands` for ``async with``.
        """
        return AlembicConnectionContext(commands=self, connection=connection)

    def upgrade(
        self,
        revision: str = "head",
        sql: bool = False,
        tag: "Optional[str]" = None,
    ) -> None:
        """Upgrade the database to a specified revision.

        Args:
            revision (str): The target revision to upgrade to.
            sql (bool): If True, generate SQL script instead of applying changes.
            tag (str | None): An optional tag to apply to the migration.
        """

        return migration_command.upgrade(config=self.config, revision=revision, tag=tag, sql=sql)

    def downgrade(
        self,
        revision: str = "head",
        sql: bool = False,
        tag: "Optional[str]" = None,
    ) -> None:
        """Downgrade the database to a specified revision.

        Args:
            revision (str): The target revision to downgrade to.
            sql (bool): If True, generate SQL script instead of applying changes.
            tag (str | None): An optional tag to apply to the migration.
        """
        return migration_command.downgrade(config=self.config, revision=revision, tag=tag, sql=sql)

    def branches(self, verbose: bool = False) -> None:
        """Show current branch points in the script directory.

        Args:
            verbose (bool): If True, display detailed information.
        """
        return migration_command.branches(config=self.config, verbose=verbose)

    def check(self) -> None:
        """Check for pending upgrade operations.

        This method checks if there are any pending upgrade operations
        that need to be applied to the database.
        """
        return migration_command.check(config=self.config)

    def current(self, verbose: bool = False) -> None:
        """Display the current revision of the database.

        Args:
            verbose (bool): If True, display detailed information.
        """
        return migration_command.current(self.config, verbose=verbose)

    def edit(self, revision: str) -> None:
        """Edit the revision script using the system editor.

        Args:
            revision (str): The revision identifier to edit.
        """
        return migration_command.edit(config=self.config, rev=revision)

    def ensure_version(self, sql: bool = False) -> None:
        """Ensure the alembic version table exists.

        Args:
            sql (bool): If True, generate SQL script instead of applying changes.
        """
        return migration_command.ensure_version(config=self.config, sql=sql)

    def heads(self, verbose: bool = False, resolve_dependencies: bool = False) -> None:
        """Show current available heads in the script directory.

        Args:
            verbose (bool): If True, display detailed information.
            resolve_dependencies (bool): If True, resolve dependencies between heads.
        """
        return migration_command.heads(config=self.config, verbose=verbose, resolve_dependencies=resolve_dependencies)

    def history(
        self,
        rev_range: "Optional[str]" = None,
        verbose: bool = False,
        indicate_current: bool = False,
    ) -> None:
        """List changeset scripts in chronological order.

        Args:
            rev_range (str | None): The revision range to display.
            verbose (bool): If True, display detailed information.
            indicate_current (bool): If True, indicate the current revision.
        """
        return migration_command.history(
            config=self.config,
            rev_range=rev_range,
            verbose=verbose,
            indicate_current=indicate_current,
        )

    def merge(
        self,
        revisions: str,
        message: "Optional[str]" = None,
        branch_label: "Optional[str]" = None,
        rev_id: "Optional[str]" = None,
    ) -> "Union[Script, None]":
        """Merge two revisions together.

        Args:
            revisions (str): The revisions to merge.
            message (str | None): The commit message for the merge.
            branch_label (str | None): The branch label for the merge.
            rev_id (str | None): The revision ID for the merge.

        Returns:
            Script | None: The resulting script from the merge.
        """
        return migration_command.merge(
            config=self.config,
            revisions=revisions,
            message=message,
            branch_label=branch_label,
            rev_id=rev_id,
        )

    def revision(
        self,
        message: "Optional[str]" = None,
        autogenerate: bool = False,
        sql: bool = False,
        head: str = "head",
        splice: bool = False,
        branch_label: "Optional[str]" = None,
        version_path: "Optional[str]" = None,
        rev_id: "Optional[str]" = None,
        depends_on: "Optional[str]" = None,
        process_revision_directives: "Optional[ProcessRevisionDirectiveFn]" = None,
    ) -> "Union[Script, list[Optional[Script]], None]":
        """Create a new revision file.

        Args:
            message (str | None): The commit message for the revision.
            autogenerate (bool): If True, autogenerate the revision script.
            sql (bool): If True, generate SQL script instead of applying changes.
            head (str): The head revision to base the new revision on.
            splice (bool): If True, create a splice revision.
            branch_label (str | None): The branch label for the revision.
            version_path (str | None): The path for the version file.
            rev_id (str | None): The revision ID for the new revision.
            depends_on (str | None): The revisions this revision depends on.
            process_revision_directives (ProcessRevisionDirectiveFn | None): A function to process revision directives.

        Returns:
            Script | List[Script | None] | None: The resulting script(s) from the revision.
        """
        return migration_command.revision(
            config=self.config,
            message=message,
            autogenerate=autogenerate,
            sql=sql,
            head=head,
            splice=splice,
            branch_label=branch_label,
            version_path=version_path,
            rev_id=rev_id,
            depends_on=depends_on,
            process_revision_directives=process_revision_directives,
        )

    def show(
        self,
        rev: Any,
    ) -> None:
        """Show the revision(s) denoted by the given symbol.

        Args:
            rev (Any): The revision symbol to display.
        """
        return migration_command.show(config=self.config, rev=rev)

    def init(
        self,
        directory: str,
        package: bool = False,
        multidb: bool = False,
    ) -> None:
        """Initialize a new scripts directory.

        Args:
            directory (str): The directory to initialize.
            package (bool): If True, create a package.
            multidb (bool): If True, initialize for multiple databases.
        """
        template = "sync"
        if isinstance(self.sqlalchemy_config, SQLAlchemyAsyncConfig):
            template = "asyncio"
        if multidb:
            template = f"{template}-multidb"
            msg = "Multi database Alembic configurations are not currently supported."
            raise NotImplementedError(msg)
        return migration_command.init(
            config=self.config,
            directory=directory,
            template=template,
            package=package,
        )

    def list_templates(self) -> None:
        """List available templates.

        This method lists all available templates for alembic initialization.
        """
        return migration_command.list_templates(config=self.config)

    def stamp(
        self,
        revision: str,
        sql: bool = False,
        tag: "Optional[str]" = None,
        purge: bool = False,
    ) -> None:
        """Stamp the revision table with the given revision.

        Args:
            revision (str): The revision to stamp.
            sql (bool): If True, generate SQL script instead of applying changes.
            tag (str | None): An optional tag to apply to the migration.
            purge (bool): If True, purge the revision history.
        """
        return migration_command.stamp(config=self.config, revision=revision, sql=sql, tag=tag, purge=purge)

    def _get_alembic_command_config(self) -> "AlembicCommandConfig":
        """Get the Alembic command configuration.

        Returns:
            AlembicCommandConfig: The configuration for Alembic commands.
        """
        kwargs: dict[str, Any] = {}
        if self.sqlalchemy_config.alembic_config.toml_file:
            kwargs["toml_file"] = self.sqlalchemy_config.alembic_config.toml_file
        if self.sqlalchemy_config.alembic_config.script_config:
            kwargs["file_"] = self.sqlalchemy_config.alembic_config.script_config
        if self.sqlalchemy_config.alembic_config.template_path:
            kwargs["template_directory"] = self.sqlalchemy_config.alembic_config.template_path
        kwargs.update(
            {
                "engine": self.sqlalchemy_config.get_engine(),
                "bind_key": self.sqlalchemy_config.bind_key,
                "version_table_name": self.sqlalchemy_config.alembic_config.version_table_name,
                "version_table_schema": self.sqlalchemy_config.alembic_config.version_table_schema,
                "render_as_batch": self.sqlalchemy_config.alembic_config.render_as_batch,
                "compare_type": self.sqlalchemy_config.alembic_config.compare_type,
                "user_module_prefix": self.sqlalchemy_config.alembic_config.user_module_prefix,
            },
        )
        self.config = AlembicCommandConfig(**kwargs)
        self.config.set_main_option("script_location", self.sqlalchemy_config.alembic_config.script_location)
        return self.config


class AsyncAlembicCommands:
    """Async wrapper executing :class:`AlembicCommands` over a shared :class:`~sqlalchemy.ext.asyncio.AsyncConnection`.

    Each command runs through :meth:`~sqlalchemy.ext.asyncio.AsyncConnection.run_sync`
    so Alembic migrations can run inside an active asyncio event loop without
    manual greenlet bridging or nested ``asyncio.run()`` calls.
    """

    __slots__ = ("_commands", "_connection", "_is_active")

    def __init__(
        self,
        commands: "AlembicCommands",
        connection: AsyncConnection,
        is_active: "Optional[Callable[[], bool]]" = None,
    ) -> None:
        """Initialize the AsyncAlembicCommands wrapper.

        Args:
            commands: The underlying :class:`AlembicCommands` instance.
            connection: Active :class:`~sqlalchemy.ext.asyncio.AsyncConnection` to execute commands on.
            is_active: Optional predicate returning ``False`` once the owning context has exited.
        """
        self._commands = commands
        self._connection = connection
        self._is_active = is_active

    @property
    def config(self) -> "AlembicCommandConfig":
        """Return the underlying Alembic command configuration."""
        return self._commands.config

    @property
    def sqlalchemy_config(self) -> "Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]":
        """Return the underlying SQLAlchemy configuration."""
        return self._commands.sqlalchemy_config

    @property
    def connection(self) -> AsyncConnection:
        """Return the active async connection bound to this context."""
        return self._connection

    async def _run(
        self,
        fn: "Callable[_P, _R]",
        *args: "_P.args",
        **kwargs: "_P.kwargs",
    ) -> "_R":
        if self._is_active is not None and not self._is_active():
            msg = "Cannot run Alembic commands after exiting the 'use_connection()' context."
            raise ImproperConfigurationError(msg)

        def _invoke(sync_connection: Connection) -> "_R":
            previous = self._commands.config.attributes.get("connection", _UNSET)
            self._commands.config.attributes["connection"] = sync_connection
            try:
                return fn(*args, **kwargs)
            finally:
                if previous is _UNSET:
                    self._commands.config.attributes.pop("connection", None)
                else:
                    self._commands.config.attributes["connection"] = previous

        return await self._connection.run_sync(_invoke)

    async def upgrade(
        self,
        revision: str = "head",
        sql: bool = False,
        tag: "Optional[str]" = None,
    ) -> None:
        """Run :meth:`AlembicCommands.upgrade` on the bound async connection."""
        return await self._run(self._commands.upgrade, revision=revision, sql=sql, tag=tag)

    async def downgrade(
        self,
        revision: str = "head",
        sql: bool = False,
        tag: "Optional[str]" = None,
    ) -> None:
        """Run :meth:`AlembicCommands.downgrade` on the bound async connection."""
        return await self._run(self._commands.downgrade, revision=revision, sql=sql, tag=tag)

    async def branches(self, verbose: bool = False) -> None:
        """Run :meth:`AlembicCommands.branches` on the bound async connection."""
        return await self._run(self._commands.branches, verbose=verbose)

    async def check(self) -> None:
        """Run :meth:`AlembicCommands.check` on the bound async connection."""
        return await self._run(self._commands.check)

    async def current(self, verbose: bool = False) -> None:
        """Run :meth:`AlembicCommands.current` on the bound async connection."""
        return await self._run(self._commands.current, verbose=verbose)

    async def edit(self, revision: str) -> None:
        """Run :meth:`AlembicCommands.edit` on the bound async connection."""
        return await self._run(self._commands.edit, revision=revision)

    async def ensure_version(self, sql: bool = False) -> None:
        """Run :meth:`AlembicCommands.ensure_version` on the bound async connection."""
        return await self._run(self._commands.ensure_version, sql=sql)

    async def heads(self, verbose: bool = False, resolve_dependencies: bool = False) -> None:
        """Run :meth:`AlembicCommands.heads` on the bound async connection."""
        return await self._run(
            self._commands.heads,
            verbose=verbose,
            resolve_dependencies=resolve_dependencies,
        )

    async def history(
        self,
        rev_range: "Optional[str]" = None,
        verbose: bool = False,
        indicate_current: bool = False,
    ) -> None:
        """Run :meth:`AlembicCommands.history` on the bound async connection."""
        return await self._run(
            self._commands.history,
            rev_range=rev_range,
            verbose=verbose,
            indicate_current=indicate_current,
        )

    async def merge(
        self,
        revisions: str,
        message: "Optional[str]" = None,
        branch_label: "Optional[str]" = None,
        rev_id: "Optional[str]" = None,
    ) -> "Union[Script, None]":
        """Run :meth:`AlembicCommands.merge` on the bound async connection.

        Returns:
            The resulting merge script, if any.
        """
        return await self._run(
            self._commands.merge,
            revisions=revisions,
            message=message,
            branch_label=branch_label,
            rev_id=rev_id,
        )

    async def revision(
        self,
        message: "Optional[str]" = None,
        autogenerate: bool = False,
        sql: bool = False,
        head: str = "head",
        splice: bool = False,
        branch_label: "Optional[str]" = None,
        version_path: "Optional[str]" = None,
        rev_id: "Optional[str]" = None,
        depends_on: "Optional[str]" = None,
        process_revision_directives: "Optional[ProcessRevisionDirectiveFn]" = None,
    ) -> "Union[Script, list[Optional[Script]], None]":
        """Run :meth:`AlembicCommands.revision` on the bound async connection.

        Returns:
            The resulting script(s) from the revision.
        """
        return await self._run(
            self._commands.revision,
            message=message,
            autogenerate=autogenerate,
            sql=sql,
            head=head,
            splice=splice,
            branch_label=branch_label,
            version_path=version_path,
            rev_id=rev_id,
            depends_on=depends_on,
            process_revision_directives=process_revision_directives,
        )

    async def show(self, rev: Any) -> None:
        """Run :meth:`AlembicCommands.show` on the bound async connection."""
        return await self._run(self._commands.show, rev=rev)

    async def init(
        self,
        directory: str,
        package: bool = False,
        multidb: bool = False,
    ) -> None:
        """Run :meth:`AlembicCommands.init` on the bound async connection."""
        return await self._run(self._commands.init, directory=directory, package=package, multidb=multidb)

    async def list_templates(self) -> None:
        """Run :meth:`AlembicCommands.list_templates` on the bound async connection."""
        return await self._run(self._commands.list_templates)

    async def stamp(
        self,
        revision: str,
        sql: bool = False,
        tag: "Optional[str]" = None,
        purge: bool = False,
    ) -> None:
        """Run :meth:`AlembicCommands.stamp` on the bound async connection."""
        return await self._run(self._commands.stamp, revision=revision, sql=sql, tag=tag, purge=purge)


class AlembicConnectionContext:
    """Sync and async context manager binding a shared connection to :class:`AlembicCommands`.

    Manages ``config.attributes["connection"]`` safely across normal exits,
    exceptions, and nested contexts. Opens a connection from ``config.engine``
    when none is provided, and leaves caller-supplied connections and engines
    under the caller's lifecycle control.
    """

    __slots__ = (
        "_async_commands",
        "_async_stack",
        "_commands",
        "_connection",
        "_entered",
        "_managed_async_connection",
        "_managed_sync_connection",
        "_previous_connection",
        "_sync_stack",
    )

    def __init__(
        self,
        commands: "AlembicCommands",
        connection: "Optional[Union[Connection, AsyncConnection]]" = None,
    ) -> None:
        """Initialize the connection context.

        Args:
            commands: The :class:`AlembicCommands` instance to bind.
            connection: Optional active sync or async SQLAlchemy connection.
        """
        self._commands = commands
        self._connection = connection
        self._entered = False
        self._previous_connection: Any = _UNSET
        self._sync_stack: Optional[contextlib.ExitStack] = None
        self._async_stack: Optional[contextlib.AsyncExitStack] = None
        self._async_commands: Optional[AsyncAlembicCommands] = None
        self._managed_sync_connection: Optional[Connection] = None
        self._managed_async_connection: Optional[AsyncConnection] = None

    def _restore_connection_attribute(self) -> None:
        previous = self._previous_connection
        self._previous_connection = _UNSET
        if previous is _UNSET:
            self._commands.config.attributes.pop("connection", None)
        else:
            self._commands.config.attributes["connection"] = previous

    def _resolve_sync_connection(self, stack: contextlib.ExitStack) -> "tuple[Connection, bool]":
        conn: Any = self._connection
        if conn is not None:
            if isinstance(conn, AsyncConnection):
                msg = "An asynchronous AsyncConnection cannot be used in a sync context. Use 'async with' instead."
                raise ImproperConfigurationError(msg)
            if not isinstance(conn, Connection):
                msg = f"Expected a synchronous SQLAlchemy Connection, got {type(conn).__name__}."
                raise ImproperConfigurationError(msg)
            if conn.closed:
                msg = "Cannot use a closed SQLAlchemy Connection."
                raise ImproperConfigurationError(msg)
            return conn, False

        engine: Optional[Union[Engine, AsyncEngine]] = getattr(self._commands.config, "engine", None)
        if isinstance(engine, AsyncEngine):
            msg = (
                "An asynchronous engine cannot be used in a sync context without a synchronous Connection. "
                "Use 'async with' instead."
            )
            raise ImproperConfigurationError(msg)
        if not isinstance(engine, Engine):
            msg = "Cannot open a migration connection when AlembicCommandConfig.engine is not configured."
            raise ImproperConfigurationError(msg)
        return stack.enter_context(engine.connect()), True

    async def _resolve_async_connection(
        self,
        stack: contextlib.AsyncExitStack,
    ) -> "tuple[AsyncConnection, Connection, bool]":
        conn: Any = self._connection
        if conn is not None:
            if isinstance(conn, Connection):
                msg = "A synchronous Connection cannot be used in an async context. Use 'with' instead."
                raise ImproperConfigurationError(msg)
            if not isinstance(conn, AsyncConnection):
                msg = f"Expected an asynchronous SQLAlchemy AsyncConnection, got {type(conn).__name__}."
                raise ImproperConfigurationError(msg)
            sync_conn = conn.sync_connection
            if sync_conn is None:
                msg = "The supplied AsyncConnection has not been started. Enter it with 'async with' first."
                raise ImproperConfigurationError(msg)
            if conn.closed:
                msg = "Cannot use a closed SQLAlchemy AsyncConnection."
                raise ImproperConfigurationError(msg)
            return conn, sync_conn, False

        engine: Optional[Union[Engine, AsyncEngine]] = getattr(self._commands.config, "engine", None)
        if isinstance(engine, Engine):
            msg = "A synchronous engine cannot be used in an async context. Use 'with' instead."
            raise ImproperConfigurationError(msg)
        if not isinstance(engine, AsyncEngine):
            msg = "Cannot open a migration connection when AlembicCommandConfig.engine is not configured."
            raise ImproperConfigurationError(msg)
        async_conn = await stack.enter_async_context(engine.connect())
        sync_conn = async_conn.sync_connection
        if sync_conn is None:  # pragma: no cover
            msg = "Failed to acquire an active synchronous proxy connection from AsyncEngine."
            raise ImproperConfigurationError(msg)
        return async_conn, sync_conn, True

    def __enter__(self) -> "AlembicCommands":
        """Bind a synchronous connection and return :class:`AlembicCommands`.

        Raises:
            ImproperConfigurationError: If the context is already active, the
                connection or engine is incompatible with sync execution, or the
                connection is closed.

        Returns:
            The bound :class:`AlembicCommands` instance.
        """
        if self._entered:
            msg = "AlembicConnectionContext is already active and cannot be re-entered while open."
            raise ImproperConfigurationError(msg)

        stack = contextlib.ExitStack()
        bound = False
        try:
            sync_conn, managed = self._resolve_sync_connection(stack)
            self._previous_connection = self._commands.config.attributes.get("connection", _UNSET)
            self._commands.config.attributes["connection"] = sync_conn
            bound = True
            self._sync_stack = stack
            self._managed_sync_connection = sync_conn if managed else None
            self._entered = True
        except BaseException:
            if bound:
                self._restore_connection_attribute()
            stack.__exit__(*sys.exc_info())
            raise
        return self._commands

    def __exit__(
        self,
        exc_type: "Optional[type[BaseException]]",
        exc_val: "Optional[BaseException]",
        exc_tb: "Optional[TracebackType]",
    ) -> None:
        """Restore ``config.attributes["connection"]`` and close any managed connection."""
        stack = self._sync_stack
        managed_conn = self._managed_sync_connection
        self._sync_stack = None
        self._managed_sync_connection = None
        self._entered = False
        try:
            self._restore_connection_attribute()
            if (
                exc_type is None
                and managed_conn is not None
                and not managed_conn.closed
                and managed_conn.in_transaction()
            ):
                managed_conn.commit()
        finally:
            if stack is not None:
                stack.__exit__(exc_type, exc_val, exc_tb)

    async def __aenter__(self) -> "AsyncAlembicCommands":
        """Bind an asynchronous connection and return :class:`AsyncAlembicCommands`.

        Raises:
            ImproperConfigurationError: If the context is already active, the
                connection or engine is incompatible with async execution, or
                the connection is unstarted or closed.

        Returns:
            An :class:`AsyncAlembicCommands` wrapper bound to the active connection.
        """
        if self._entered:
            msg = "AlembicConnectionContext is already active and cannot be re-entered while open."
            raise ImproperConfigurationError(msg)

        stack = contextlib.AsyncExitStack()
        bound = False
        try:
            async_conn, sync_conn, managed = await self._resolve_async_connection(stack)
            self._previous_connection = self._commands.config.attributes.get("connection", _UNSET)
            self._commands.config.attributes["connection"] = sync_conn
            bound = True
            async_commands: Optional[AsyncAlembicCommands] = None
            async_commands = AsyncAlembicCommands(
                commands=self._commands,
                connection=async_conn,
                is_active=lambda: self._entered and self._async_commands is async_commands,
            )
            self._async_stack = stack
            self._async_commands = async_commands
            self._managed_async_connection = async_conn if managed else None
            self._entered = True
        except BaseException:
            if bound:
                self._restore_connection_attribute()
            await stack.__aexit__(*sys.exc_info())
            raise
        return async_commands

    async def __aexit__(
        self,
        exc_type: "Optional[type[BaseException]]",
        exc_val: "Optional[BaseException]",
        exc_tb: "Optional[TracebackType]",
    ) -> None:
        """Restore ``config.attributes["connection"]`` and close any managed async connection."""
        stack = self._async_stack
        managed_conn = self._managed_async_connection
        self._async_stack = None
        self._async_commands = None
        self._managed_async_connection = None
        self._entered = False
        try:
            self._restore_connection_attribute()
            if (
                exc_type is None
                and managed_conn is not None
                and managed_conn.sync_connection is not None
                and not managed_conn.closed
                and managed_conn.in_transaction()
            ):
                await managed_conn.commit()
        finally:
            if stack is not None:
                await stack.__aexit__(exc_type, exc_val, exc_tb)

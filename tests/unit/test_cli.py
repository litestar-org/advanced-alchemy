from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import types
import uuid
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import click
import pytest
from click.testing import CliRunner
from sqlalchemy import String, select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from advanced_alchemy.alembic.commands import AlembicCommandConfig
from advanced_alchemy.cli import (
    add_migration_commands,
    discover_config_from_pyproject,
    find_pyproject_toml,
    get_alchemy_group,
    parse_pyproject_config,
    resolve_config_async,
    resolve_config_sync,
)
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.utils.cli_tools import BYTE_SIZE

if TYPE_CHECKING:
    from click import Group

MODULE_PREFIX = "cli_test_config_"


@pytest.fixture
def cli_runner() -> Generator[CliRunner, None, None]:
    """Create a Click CLI test runner."""
    yield CliRunner()


@pytest.fixture
def mock_config() -> Generator[MagicMock, None, None]:
    """Create a mock SQLAlchemy config."""
    config = MagicMock()
    config.bind_key = "default"
    config.alembic_config.script_location = "migrations"
    config.get_engine.return_value = MagicMock(spec=AsyncEngine)
    yield config


@pytest.fixture
def mock_context(mock_config: MagicMock) -> Generator[MagicMock, None, None]:
    """Create a mock Click context."""
    ctx = MagicMock()
    ctx.obj = {"configs": [mock_config]}
    yield ctx


@pytest.fixture
def database_cli(mock_context: MagicMock) -> Generator[Group, None, None]:
    """Create the database CLI group."""
    cli_group = get_alchemy_group()
    cli_group = add_migration_commands()
    cli_group.ctx = mock_context  # pyright: ignore[reportAttributeAccessIssue]
    yield cli_group


@pytest.fixture
def cleanup_test_modules() -> Iterator[None]:
    """Clean up dynamically imported test modules from sys.modules after each test."""
    modules_before = set(sys.modules.keys())
    yield
    modules_after = set(sys.modules.keys())
    test_modules = {m for m in modules_after - modules_before if m.startswith(MODULE_PREFIX)}
    for module in test_modules:
        sys.modules.pop(module, None)


def _create_module(path: Path, content: str) -> str:
    """Write a temporary Python module file and return its importable stem name."""
    module_name = f"{MODULE_PREFIX}{uuid.uuid4().hex}"
    (path / f"{module_name}.py").write_text(content)
    return module_name


def test_show_current_revision(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the show-current-revision command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "show-current-revision"],
        )
        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.current.assert_called_once_with(verbose=False)


@pytest.mark.parametrize(
    "args",
    [
        ["show-current-revision", "--config", "tests.unit.fixtures.configs"],
        ["show-current-revision", "-c", "tests.unit.fixtures.configs"],
        ["-c", "tests.unit.fixtures.configs", "show-current-revision"],
        ["--config", "tests.unit.fixtures:configs", "show-current-revision"],
        ["show-current-revision", "--config", "tests.unit.fixtures:configs"],
        ["upgrade", "--config", "tests.unit.fixtures.configs", "--no-prompt", "head"],
        ["downgrade", "-c", "tests.unit.fixtures.configs", "--no-prompt"],
    ],
)
def test_config_option_before_and_after_subcommand(
    cli_runner: CliRunner,
    database_cli: Group,
    args: list[str],
) -> None:
    """Test that --config / -c works both before and after the subcommand name with dot or colon syntax."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(database_cli, args)
        assert result.exit_code == 0, result.output
        mock_alembic.assert_called_once()


def test_missing_config_option_fails(cli_runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that invoking a subcommand without any config source fails with a helpful message."""
    monkeypatch.chdir(tmp_path)
    cli_group = add_migration_commands()
    result = cli_runner.invoke(cli_group, ["show-current-revision"], env={"ALCHEMY_CONFIG": ""})
    assert result.exit_code == 1
    assert "Error: No Advanced Alchemy config found." in result.output
    assert "--config" in result.output
    assert "ALCHEMY_CONFIG" in result.output
    assert "[tool.advanced-alchemy]" in result.output


@pytest.mark.parametrize("no_prompt", [True, False])
def test_downgrade_database(
    cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock, no_prompt: bool
) -> None:
    """Test the downgrade command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        args = ["--config", "tests.unit.fixtures.configs", "downgrade"]
        if no_prompt:
            args.append("--no-prompt")

        result = cli_runner.invoke(database_cli, args)

        if no_prompt:
            assert result.exit_code == 0
            mock_alembic.assert_called_once()
            mock_alembic.return_value.downgrade.assert_called_once_with(revision="-1", sql=False, tag=None)
        else:
            assert result.exit_code == 1
            assert "Are you sure you want to downgrade" in result.output


@pytest.mark.parametrize("no_prompt", [True, False])
def test_upgrade_database(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock, no_prompt: bool) -> None:
    """Test the upgrade command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        args = ["--config", "tests.unit.fixtures.configs", "upgrade", "head"]
        if no_prompt:
            args.append("--no-prompt")

        result = cli_runner.invoke(database_cli, args)

        if no_prompt:
            assert result.exit_code == 0
            mock_alembic.assert_called_once()
            mock_alembic.return_value.upgrade.assert_called_once_with(revision="head", sql=False, tag=None)
        else:
            assert result.exit_code == 1
            assert "Are you sure you want migrate the database" in result.output


def test_init_alembic(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the init command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "init", "--no-prompt", "migrations"],
        )
        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.init.assert_called_once_with(directory="migrations", multidb=False, package=True)


def test_make_migrations(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the make-migrations command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "make-migrations", "--no-prompt", "-m", "test migration"],
        )
        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.revision.assert_called_once()


def test_drop_all(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the drop-all command."""
    result = cli_runner.invoke(database_cli, ["--config", "tests.unit.fixtures.configs", "drop-all", "--no-prompt"])
    assert result.exit_code == 0


def test_dump_data(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock, tmp_path: Path) -> None:
    """Test the dump-data command."""
    result = cli_runner.invoke(
        database_cli,
        ["--config", "tests.unit.fixtures.configs", "dump-data", "--table", "test_table", "--dir", str(tmp_path)],
    )
    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1024", 1024),
        ("1024b", 1024),
        ("10K", 10240),
        ("10kb", 10240),
        ("512KiB", 524288),
        ("50M", 52428800),
        ("50mb", 52428800),
        ("2GiB", 2147483648),
        ("2g", 2147483648),
        (" 7M ", 7340032),
        (4096, 4096),
    ],
    ids=[
        "bytes-plain",
        "bytes-suffix-b",
        "kib-short",
        "kib-kb",
        "kib-full",
        "mib-short",
        "mib-mb",
        "gib-full",
        "gib-short",
        "whitespace-trimmed",
        "int-passthrough",
    ],
)
def test_byte_size_param_type_converts(value: object, expected: int) -> None:
    """BYTE_SIZE converts whole-number byte strings and ints into integer byte counts."""
    assert BYTE_SIZE.convert(value, None, None) == expected


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("abc", "is not a valid size; use a whole number of bytes"),
        ("1.5K", "is not a valid size; use a whole number of bytes"),
        ("-5", "is not a valid size; use a whole number of bytes"),
        ("10T", "is not a valid size; use a whole number of bytes"),
        ("1024iB", "is not a valid size; use a whole number of bytes"),
        ("5 M", "is not a valid size; use a whole number of bytes"),
        ("", "is not a valid size; use a whole number of bytes"),
        ("M", "is not a valid size; use a whole number of bytes"),
        ("0", "the size must be at least 1 byte"),
        ("0K", "the size must be at least 1 byte"),
        (0, "the size must be at least 1 byte"),
    ],
    ids=[
        "grammar-alpha",
        "grammar-decimal",
        "grammar-negative",
        "grammar-unsupported-unit",
        "grammar-missing-prefix",
        "grammar-inner-space",
        "grammar-empty",
        "grammar-unit-only",
        "minimum-str-zero",
        "minimum-zero-unit",
        "minimum-int-zero",
    ],
)
def test_byte_size_param_type_rejects(value: object, match: str) -> None:
    """BYTE_SIZE rejects invalid grammar and sub-byte values with BadParameter."""
    with pytest.raises(click.BadParameter, match=match):
        BYTE_SIZE.convert(value, None, None)


@pytest.mark.parametrize(
    ("extra_args", "expected_kwargs"),
    [
        (
            [],
            {"file_format": "json", "compression": None, "max_bytes": None, "max_records": None},
        ),
        (
            ["--format", "jsonl", "--compression", "gzip", "--max-file-size", "50M"],
            {"file_format": "jsonl", "compression": "gzip", "max_bytes": 52428800, "max_records": None},
        ),
        (
            ["--format", "csv", "--compression", "zip", "--max-records", "500"],
            {"file_format": "csv", "compression": "zip", "max_bytes": None, "max_records": 500},
        ),
        (
            ["--compression", "none", "--max-file-size", "1024", "--max-records", "1"],
            {"file_format": "json", "compression": None, "max_bytes": 1024, "max_records": 1},
        ),
    ],
    ids=["defaults", "jsonl-gzip-50M", "csv-zip-500-records", "none-1024-1"],
)
def test_dump_data_passes_fixture_options(
    cli_runner: CliRunner,
    database_cli: Group,
    tmp_path: Path,
    extra_args: list[str],
    expected_kwargs: dict[str, object],
) -> None:
    """dump-data passes format, compression, max-file-size, and max-records to dump_tables."""
    base_args = [
        "--config",
        "tests.unit.fixtures.configs",
        "dump-data",
        "--table",
        "test_table",
        "--dir",
        str(tmp_path),
    ]
    with patch("advanced_alchemy.alembic.utils.dump_tables", new_callable=AsyncMock) as mock_dump:
        result = cli_runner.invoke(database_cli, [*base_args, *extra_args])

    assert result.exit_code == 0, result.output
    assert mock_dump.await_args is not None
    assert mock_dump.await_args.args[0] == tmp_path
    assert mock_dump.await_args.kwargs == expected_kwargs


@pytest.mark.parametrize(
    ("extra_args", "option_name"),
    [
        (["--max-file-size", "0"], "--max-file-size"),
        (["--max-file-size", "abc"], "--max-file-size"),
        (["--max-file-size", "1.5K"], "--max-file-size"),
        (["--max-records", "0"], "--max-records"),
        (["--format", "xml"], "--format"),
        (["--compression", "bz2"], "--compression"),
    ],
    ids=[
        "max-file-size-zero",
        "max-file-size-alpha",
        "max-file-size-decimal",
        "max-records-zero",
        "format-xml",
        "compression-bz2",
    ],
)
def test_dump_data_rejects_invalid_fixture_options(
    cli_runner: CliRunner,
    database_cli: Group,
    tmp_path: Path,
    extra_args: list[str],
    option_name: str,
) -> None:
    """dump-data rejects invalid option values with exit code 2 without invoking dump_tables."""
    base_args = [
        "--config",
        "tests.unit.fixtures.configs",
        "dump-data",
        "--table",
        "test_table",
        "--dir",
        str(tmp_path),
    ]
    with patch("advanced_alchemy.alembic.utils.dump_tables", new_callable=AsyncMock) as mock_dump:
        result = cli_runner.invoke(database_cli, [*base_args, *extra_args])

    assert result.exit_code == 2
    assert "Invalid value for" in result.output
    assert option_name in result.output
    assert mock_dump.await_count == 0


def test_stamp(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the stamp command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "stamp", "head"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.stamp.assert_called_once_with(revision="head", sql=False, tag=None, purge=False)


def test_stamp_with_options(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the stamp command with all options."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "stamp", "--sql", "--tag", "v1.0", "--purge", "head"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.stamp.assert_called_once_with(revision="head", sql=True, tag="v1.0", purge=True)


def test_check(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the check command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "check"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.check.assert_called_once()


def test_edit(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the edit command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "edit", "abc123"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.edit.assert_called_once_with(revision="abc123")


def test_ensure_version(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the ensure-version command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "ensure-version"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.ensure_version.assert_called_once_with(sql=False)


def test_heads(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the heads command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "heads", "--verbose", "--resolve-dependencies"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.heads.assert_called_once_with(verbose=True, resolve_dependencies=True)


def test_history(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the history command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            [
                "--config",
                "tests.unit.fixtures.configs",
                "history",
                "--verbose",
                "--rev-range",
                "base:head",
                "--indicate-current",
            ],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.history.assert_called_once_with(
            rev_range="base:head",
            verbose=True,
            indicate_current=True,
        )


def test_merge(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the merge command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "merge", "--no-prompt", "-m", "test merge", "heads"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.merge.assert_called_once_with(
            revisions="heads",
            message="test merge",
            branch_label=None,
            rev_id=None,
        )


def test_show(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the show command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "show", "head"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.show.assert_called_once_with(rev="head")


def test_branches(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the branches command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "branches", "--verbose"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.branches.assert_called_once_with(verbose=True)


def test_list_templates(cli_runner: CliRunner, database_cli: Group, mock_context: MagicMock) -> None:
    """Test the list-templates command."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            ["--config", "tests.unit.fixtures.configs", "list-templates"],
        )

        assert result.exit_code == 0
        mock_alembic.assert_called_once()
        mock_alembic.return_value.list_templates.assert_called_once()


def test_cli_group_creation() -> None:
    """Test that the CLI group is created correctly."""
    cli_group = add_migration_commands()
    assert cli_group.name == "alchemy"
    assert "show-config" in cli_group.commands
    assert "show-current-revision" in cli_group.commands
    assert "upgrade" in cli_group.commands
    assert "downgrade" in cli_group.commands
    assert "init" in cli_group.commands
    assert "make-migrations" in cli_group.commands
    assert "drop-all" in cli_group.commands
    assert "dump-data" in cli_group.commands
    assert "stamp" in cli_group.commands
    assert "check" in cli_group.commands
    assert "edit" in cli_group.commands
    assert "ensure-version" in cli_group.commands
    assert "heads" in cli_group.commands
    assert "history" in cli_group.commands
    assert "merge" in cli_group.commands
    assert "show" in cli_group.commands
    assert "branches" in cli_group.commands
    assert "list-templates" in cli_group.commands


def test_external_config_loading(cli_runner: CliRunner) -> None:
    """Test loading config from external module in current working directory."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        config_file = temp_path / "external_config.py"
        config_file.write_text("""
from advanced_alchemy.config import SQLAlchemyAsyncConfig

config = SQLAlchemyAsyncConfig(
    connection_string="sqlite+aiosqlite:///:memory:",
    bind_key="external",
)
""")

        original_cwd = os.getcwd()
        try:
            os.chdir(temp_dir)

            cli_group = add_migration_commands()

            result = cli_runner.invoke(cli_group, ["--config", "external_config.config", "show-config"])

            assert result.exit_code == 0
            assert "external" in result.output
            assert "Error loading config" not in result.output

        finally:
            os.chdir(original_cwd)


def test_external_config_loading_multiple_configs(cli_runner: CliRunner) -> None:
    """Test loading multiple configs from external module."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        config_file = temp_path / "multi_config.py"
        config_file.write_text("""
from advanced_alchemy.config import SQLAlchemyAsyncConfig

configs = [
    SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        bind_key="primary",
    ),
    SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        bind_key="secondary",
    ),
]
""")

        original_cwd = os.getcwd()
        try:
            os.chdir(temp_dir)

            cli_group = add_migration_commands()
            result = cli_runner.invoke(cli_group, ["--config", "multi_config.configs", "show-config"])

            assert result.exit_code == 0
            assert "primary" in result.output
            assert "secondary" in result.output

        finally:
            os.chdir(original_cwd)


def test_external_config_loading_nonexistent_module(cli_runner: CliRunner) -> None:
    """Test appropriate error when external module doesn't exist."""
    with tempfile.TemporaryDirectory() as temp_dir:
        original_cwd = os.getcwd()
        try:
            os.chdir(temp_dir)

            cli_group = add_migration_commands()
            result = cli_runner.invoke(cli_group, ["--config", "nonexistent_module.config", "show-current-revision"])

            assert result.exit_code == 1
            assert "Error loading config" in result.output
            assert "No module named 'nonexistent_module'" in result.output

        finally:
            os.chdir(original_cwd)


def test_external_config_loading_nonexistent_attribute(cli_runner: CliRunner) -> None:
    """Test appropriate error when module exists but attribute doesn't."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        config_file = temp_path / "bad_config.py"
        config_file.write_text("""
from advanced_alchemy.config import SQLAlchemyAsyncConfig

some_other_var = "not a config"
""")

        original_cwd = os.getcwd()
        try:
            os.chdir(temp_dir)

            cli_group = add_migration_commands()
            result = cli_runner.invoke(cli_group, ["--config", "bad_config.missing_attr", "show-current-revision"])

            assert result.exit_code == 1
            assert "Error loading config" in result.output

        finally:
            os.chdir(original_cwd)


def test_sync_callable_config_loading(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
) -> None:
    """Test loading config from a synchronous factory callable via the CLI."""
    module_name = _create_module(
        tmp_path,
        """
from advanced_alchemy.config import SQLAlchemySyncConfig

def get_database_config():
    return SQLAlchemySyncConfig(
        connection_string="sqlite:///:memory:",
        bind_key="sync_callable",
    )
""",
    )
    monkeypatch.chdir(tmp_path)
    result = cli_runner.invoke(
        add_migration_commands(),
        ["--config", f"{module_name}:get_database_config", "--validate-config", "show-config"],
    )
    assert result.exit_code == 0, result.output
    assert "Successfully loaded 1 config(s)" in result.output
    assert "sync_callable" in result.output
    assert "(sync)" in result.output


def test_async_callable_config_loading(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
) -> None:
    """Test loading config from an asynchronous coroutine factory via the CLI."""
    module_name = _create_module(
        tmp_path,
        """
import asyncio
from advanced_alchemy.config import SQLAlchemyAsyncConfig

async def get_database_config():
    await asyncio.sleep(0.001)
    return SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        bind_key="async_callable",
    )
""",
    )
    monkeypatch.chdir(tmp_path)
    result = cli_runner.invoke(
        add_migration_commands(),
        ["show-config", "--config", f"{module_name}:get_database_config", "--validate-config"],
    )
    assert result.exit_code == 0, result.output
    assert "Successfully loaded 1 config(s)" in result.output
    assert "async_callable" in result.output
    assert "(async-capable)" in result.output


async def test_resolve_config_async_function(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test resolve_config_async with both sync and async callables."""
    module_name = _create_module(
        tmp_path,
        """
from advanced_alchemy.config import SQLAlchemyAsyncConfig, SQLAlchemySyncConfig

def get_sync():
    return SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="sync_bind")

async def get_async():
    return [
        SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:", bind_key="async_bind"),
    ]
""",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    sync_cfg = await resolve_config_async(f"{module_name}:get_sync")
    async_cfgs = await resolve_config_async(f"{module_name}.get_async")
    assert not isinstance(sync_cfg, list)
    assert sync_cfg.bind_key == "sync_bind"
    assert isinstance(async_cfgs, list)
    assert len(async_cfgs) == 1
    assert async_cfgs[0].bind_key == "async_bind"


def test_wrapper_object_config_unwrapping(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
) -> None:
    """Test that wrapper objects exposing .config (such as plugins/extensions) unwrap cleanly."""
    module_name = _create_module(
        tmp_path,
        """
from advanced_alchemy.config import SQLAlchemySyncConfig

class PluginWrapper:
    def __init__(self) -> None:
        self.config = [
            SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="wrapped_primary"),
            SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="wrapped_secondary"),
        ]

plugin = PluginWrapper()
""",
    )
    monkeypatch.chdir(tmp_path)
    result = cli_runner.invoke(
        add_migration_commands(),
        ["--config", f"{module_name}:plugin", "--validate-config", "show-config"],
    )
    assert result.exit_code == 0, result.output
    assert "Successfully loaded 2 config(s)" in result.output
    assert "wrapped_primary" in result.output
    assert "wrapped_secondary" in result.output


def test_module_reference_reports_its_config_attributes(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
) -> None:
    """Pointing --config at a module names the module:attribute reference to use."""
    module_name = _create_module(
        tmp_path,
        """
from advanced_alchemy.config import SQLAlchemySyncConfig

database_config = SQLAlchemySyncConfig(
    connection_string="sqlite:///:memory:",
    bind_key="app",
)
""",
    )
    monkeypatch.chdir(tmp_path)
    result = cli_runner.invoke(add_migration_commands(), ["--config", module_name, "show-config"])
    assert result.exit_code == 1
    normalized = " ".join(result.output.split())
    assert "names a module, not a database configuration" in normalized
    assert f"{module_name}:database_config" in normalized


@pytest.mark.parametrize("section_header", ["[tool.advanced-alchemy]", "[tool.advanced_alchemy]", "[tool.alchemy]"])
def test_cli_with_pyproject_sections(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
    section_header: str,
) -> None:
    """Test CLI execution with pyproject.toml config across supported tool section names."""
    module_name = _create_module(
        tmp_path,
        """
from advanced_alchemy.config import SQLAlchemySyncConfig

config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="pyproject_db")
""",
    )
    (tmp_path / "pyproject.toml").write_text(f'{section_header}\nconfig = "{module_name}:config"\n')
    monkeypatch.chdir(tmp_path)

    result = cli_runner.invoke(add_migration_commands(), ["--validate-config", "show-config"])
    assert result.exit_code == 0, result.output
    assert "Using config from pyproject.toml" in result.output
    assert "Successfully loaded 1 config(s)" in result.output
    assert "pyproject_db" in result.output


def test_cli_with_env_var_and_precedence(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
) -> None:
    """Test config precedence: CLI --config (root or subcommand) > ALCHEMY_CONFIG > pyproject.toml."""
    module_name = _create_module(
        tmp_path,
        """
from advanced_alchemy.config import SQLAlchemySyncConfig

cli_cfg = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="from_cli")
env_cfg = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="from_env")
toml_cfg = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="from_toml")
""",
    )
    (tmp_path / "pyproject.toml").write_text(f'[tool.advanced-alchemy]\nconfig = "{module_name}:toml_cfg"\n')
    monkeypatch.chdir(tmp_path)
    cli = add_migration_commands()

    env_result = cli_runner.invoke(
        cli,
        ["--validate-config", "show-config"],
        env={"ALCHEMY_CONFIG": f"{module_name}:env_cfg"},
    )
    assert env_result.exit_code == 0, env_result.output
    assert "from_env" in env_result.output
    assert "Using config from pyproject.toml" not in env_result.output

    root_cli_result = cli_runner.invoke(
        cli,
        ["--config", f"{module_name}:cli_cfg", "show-config"],
        env={"ALCHEMY_CONFIG": "nonexistent.module:bad"},
    )
    assert root_cli_result.exit_code == 0, root_cli_result.output
    assert "from_cli" in root_cli_result.output

    sub_cli_result = cli_runner.invoke(
        cli,
        ["show-config", "--config", f"{module_name}:cli_cfg"],
        env={"ALCHEMY_CONFIG": "nonexistent.module:bad"},
    )
    assert sub_cli_result.exit_code == 0, sub_cli_result.output
    assert "from_cli" in sub_cli_result.output

    both_cli_result = cli_runner.invoke(
        cli,
        ["--config", f"{module_name}:env_cfg", "show-config", "--config", f"{module_name}:cli_cfg"],
        env={"ALCHEMY_CONFIG": "nonexistent.module:bad"},
    )
    assert both_cli_result.exit_code == 0, both_cli_result.output
    assert "from_cli" in both_cli_result.output
    assert "from_env" not in both_cli_result.output


def test_cli_multiple_configs_list_and_bind_key_deduplication(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
    cli_runner: CliRunner,
) -> None:
    """Test pyproject.toml list config paths, comma-separated env var paths, and bind_key deduplication."""
    module_name = _create_module(
        tmp_path,
        """
from pathlib import Path
from advanced_alchemy.config import AlembicSyncConfig, SQLAlchemySyncConfig

cfg_v1 = SQLAlchemySyncConfig(
    connection_string="sqlite:///:memory:",
    bind_key="main",
    alembic_config=AlembicSyncConfig(script_location=Path("migrations_v1")),
)
cfg_v2 = SQLAlchemySyncConfig(
    connection_string="sqlite:///:memory:",
    bind_key="main",
    alembic_config=AlembicSyncConfig(script_location=Path("migrations_v2")),
)
cfg_secondary = SQLAlchemySyncConfig(
    connection_string="sqlite:///:memory:",
    bind_key="analytics",
    alembic_config=AlembicSyncConfig(script_location="migrations_analytics"),
)
""",
    )
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.advanced-alchemy]\nconfig = ["{module_name}:cfg_v1", "{module_name}:cfg_v2", "{module_name}:cfg_secondary"]\n'
    )
    monkeypatch.chdir(tmp_path)

    result = cli_runner.invoke(add_migration_commands(), ["--validate-config", "show-config"])
    assert result.exit_code == 0, result.output
    assert "Successfully loaded 2 config(s)" in result.output
    assert "migrations_v2" in result.output
    assert "migrations_v1" not in result.output
    assert "analytics" in result.output


def test_pyproject_discovery_parent_and_git_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test pyproject.toml upward discovery and .git boundary stopping behavior."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    (repo_root / ".git").mkdir()
    nested = repo_root / "src" / "pkg"
    nested.mkdir(parents=True)

    (tmp_path / "pyproject.toml").write_text('[tool.advanced-alchemy]\nconfig = "outer:config"\n')
    monkeypatch.chdir(nested)
    assert find_pyproject_toml() is None
    assert discover_config_from_pyproject() is None

    (repo_root / "pyproject.toml").write_text('[tool.advanced-alchemy]\nconfig = "inner:config"\n')
    assert find_pyproject_toml() == repo_root / "pyproject.toml"
    assert discover_config_from_pyproject() == "inner:config"


def test_parse_pyproject_config_validation_errors(tmp_path: Path) -> None:
    """Test ValueError on malformed TOML or non-string config entries."""
    bad_toml = tmp_path / "pyproject.toml"
    bad_toml.write_text("invalid toml {{")
    with pytest.raises(ValueError, match="Failed to parse"):
        parse_pyproject_config(bad_toml)

    bad_type = tmp_path / "pyproject.toml"
    bad_type.write_text("[tool.advanced-alchemy]\nconfig = 123\n")
    with pytest.raises(ValueError, match="must be string or list of strings"):
        parse_pyproject_config(bad_type)

    bad_list = tmp_path / "pyproject.toml"
    bad_list.write_text('[tool.advanced-alchemy]\nconfig = ["valid", 42]\n')
    with pytest.raises(ValueError, match="list items must be strings"):
        parse_pyproject_config(bad_list)


def test_resolve_config_sync_validation_errors(
    tmp_path: Path,
    cleanup_test_modules: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test ImproperConfigurationError for invalid paths, None, empty lists, and non-config values."""
    module_name = _create_module(
        tmp_path,
        """
none_val = None
empty_list = []
invalid_val = "not_a_config"
invalid_list = ["not_a_config"]
""",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(ImproperConfigurationError, match="not a valid reference"):
        resolve_config_sync(f"{module_name}:a:b")

    with pytest.raises(ImproperConfigurationError, match="resolved to None"):
        resolve_config_sync(f"{module_name}:none_val")

    with pytest.raises(ImproperConfigurationError, match="resolved to empty list"):
        resolve_config_sync(f"{module_name}:empty_list")

    with pytest.raises(ImproperConfigurationError, match="returned invalid type"):
        resolve_config_sync(f"{module_name}:invalid_val")

    with pytest.raises(ImproperConfigurationError, match="returned invalid config at index 0"):
        resolve_config_sync(f"{module_name}:invalid_list")


@pytest.mark.parametrize(
    ("extension_module", "blocked_top_level", "attrs_to_resolve"),
    [
        (
            "advanced_alchemy.extensions.litestar",
            ("click", "rich_click", "rich"),
            (
                "SQLAlchemyPlugin",
                "SQLAlchemyInitPlugin",
                "SQLAlchemySerializationPlugin",
                "SQLAlchemyAsyncConfig",
                "SQLAlchemySyncConfig",
                "SQLAlchemyDTO",
                "SQLAlchemyDTOConfig",
                "get_database_migration_plugin",
                "providers",
                "session",
                "store",
            ),
        ),
        (
            "advanced_alchemy.extensions.fastapi",
            ("click", "rich_click", "rich"),
            ("AdvancedAlchemy", "SQLAlchemyAsyncConfig", "get_database_migration_plugin", "providers"),
        ),
        ("advanced_alchemy.extensions.sanic", ("click", "rich_click", "rich"), ()),
        ("advanced_alchemy.extensions.starlette", ("click", "rich_click", "rich"), ()),
        ("advanced_alchemy.extensions.flask", ("rich_click", "rich"), ()),
    ],
)
def test_framework_extensions_do_not_require_optional_cli_packages_on_import(
    extension_module: str,
    blocked_top_level: tuple[str, ...],
    attrs_to_resolve: tuple[str, ...],
) -> None:
    """Framework extensions must import cleanly when optional CLI packages are absent."""
    pytest.importorskip(extension_module.rsplit(".", 1)[-1])
    script = (
        "import builtins, importlib\n"
        f"blocked = {set(blocked_top_level)!r}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] in blocked:\n"
        "        raise ModuleNotFoundError(f'No module named {name!r}')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        f"mod = importlib.import_module({extension_module!r})\n"
        f"for attr in {attrs_to_resolve!r}:\n"
        "    assert getattr(mod, attr) is not None\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_litestar_cli_database_group_lazy_and_missing_dependency() -> None:
    """Litestar database_group builds lazily and reports CLI install guidance when click is absent."""
    pytest.importorskip("litestar")
    script = (
        "import builtins, importlib\n"
        "from advanced_alchemy.exceptions import MissingDependencyError\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] == 'click':\n"
        "        raise ModuleNotFoundError(\"No module named 'click'\")\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "cli_mod = importlib.import_module('advanced_alchemy.extensions.litestar.cli')\n"
        "assert 'database_group' not in cli_mod.__dict__\n"
        "assert 'database_group' in dir(cli_mod)\n"
        "try:\n"
        "    _ = cli_mod.nonexistent_attr\n"
        "except AttributeError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('Expected AttributeError for unknown attribute')\n"
        "try:\n"
        "    _ = cli_mod.database_group\n"
        "except MissingDependencyError as exc:\n"
        "    msg = str(exc)\n"
        "    assert 'pip install click' in msg, msg\n"
        "    assert 'pip install advanced-alchemy[cli]' in msg, msg\n"
        "else:\n"
        "    raise AssertionError('Expected MissingDependencyError when click is blocked')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    cli_mod = __import__("advanced_alchemy.extensions.litestar.cli", fromlist=["database_group"])
    first = cli_mod.database_group
    second = cli_mod.database_group
    assert first is second
    assert isinstance(first, click.Group)
    assert first.name == "database"


@pytest.mark.parametrize(
    ("dialect_name", "expected_calls"),
    [
        ("postgresql", 1),
        ("sqlite", 0),
        ("oracle", 0),
        ("cockroachdb", 0),
    ],
)
def test_alembic_command_config_loads_postgres_enum_only_for_postgresql(
    dialect_name: str,
    expected_calls: int,
) -> None:
    """AlembicCommandConfig should only import alembic_postgresql_enum when the engine dialect is postgresql."""
    engine = MagicMock()
    engine.dialect.name = dialect_name
    engine.url.render_as_string.return_value = f"{dialect_name}://localhost/db"
    with patch(
        "advanced_alchemy.alembic.commands.importlib.import_module", side_effect=ModuleNotFoundError
    ) as mock_import:
        AlembicCommandConfig(engine=engine, version_table_name="alembic_version")
    assert mock_import.call_count == expected_calls
    if expected_calls:
        mock_import.assert_called_once_with("alembic_postgresql_enum")


def test_cli_alchemy_config_env_vs_commandline_override(
    cli_runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ALCHEMY_CONFIG env var yields to framework configs, while explicit --config overrides them."""
    from advanced_alchemy.config import SQLAlchemySyncConfig

    mod_name = f"{MODULE_PREFIX}override_{uuid.uuid4().hex[:8]}"
    mod_file = tmp_path / f"{mod_name}.py"
    mod_file.write_text(
        "from advanced_alchemy.config import SQLAlchemySyncConfig\n"
        "config = SQLAlchemySyncConfig(connection_string='sqlite:///:memory:', bind_key='cli_override')\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    framework_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", bind_key="framework_cfg")

    @click.group()
    @click.pass_context
    def framework_cli(ctx: click.Context) -> None:
        ctx.ensure_object(dict)
        ctx.obj["configs"] = [framework_config]

    add_migration_commands(framework_cli)

    env_result = cli_runner.invoke(
        framework_cli,
        ["show-config"],
        env={"ALCHEMY_CONFIG": "nonexistent.module:config"},
    )
    assert env_result.exit_code == 0
    assert "framework_cfg" in env_result.output

    cli_override_result = cli_runner.invoke(
        framework_cli,
        ["show-config", "--config", f"{mod_name}:config"],
    )
    assert cli_override_result.exit_code == 0
    assert "cli_override" in cli_override_result.output


def test_cli_invalid_pyproject_value_error_exits_cleanly(
    cli_runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid [tool.advanced-alchemy] pyproject.toml exits cleanly with code 1."""
    (tmp_path / "pyproject.toml").write_text("[tool.advanced-alchemy]\nconfig = 123\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ALCHEMY_CONFIG", raising=False)

    cli = get_alchemy_group()
    add_migration_commands(cli)
    result = cli_runner.invoke(cli, ["show-config"])
    assert result.exit_code == 1
    assert "Error loading config" in result.output


def _make_fake_console(captured: dict[str, Any]) -> type[Any]:
    class _FakeConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            captured["locals"] = locals

        def interact(self, banner: str = "") -> None:
            captured["banner"] = banner

    return _FakeConsole


def test_shell_command_registered_on_cli_and_litestar_group() -> None:
    """Verify the shell command is registered on both standalone and Litestar CLI groups."""
    from advanced_alchemy.extensions.litestar.cli import database_group

    alchemy_cli = add_migration_commands()
    assert "shell" in alchemy_cli.commands
    assert "shell" in database_group.commands


def test_shell_sync_config_discovers_models_and_runs_plain_repl(
    cli_runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify shell discovers models and populates sync config helpers with --plain."""
    from advanced_alchemy.config import SQLAlchemySyncConfig

    monkeypatch.syspath_prepend(str(tmp_path))
    mod_name = f"{MODULE_PREFIX}sync_shell_{uuid.uuid4().hex[:8]}"
    module_file = tmp_path / f"{mod_name}.py"
    module_file.write_text(
        """
from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from advanced_alchemy.config import SQLAlchemySyncConfig


class SyncShellBase(DeclarativeBase):
    pass


class SyncWidget(SyncShellBase):
    __tablename__ = "sync_widget"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


alchemy_config = SQLAlchemySyncConfig(
    connection_string="sqlite:///:memory:",
    metadata=SyncShellBase.metadata,
)
""".strip(),
        encoding="utf-8",
    )

    captured: dict[str, Any] = {}
    cli = add_migration_commands()
    try:
        with patch("code.InteractiveConsole", _make_fake_console(captured)):
            result = cli_runner.invoke(cli, ["--config", f"{mod_name}:alchemy_config", "shell", "--plain"])

        assert result.exit_code == 0, result.output
        ns = captured["locals"]
        assert isinstance(ns["config"], SQLAlchemySyncConfig)
        assert isinstance(ns["engine"], Engine)
        assert callable(ns["session_maker"])
        assert callable(ns["get_session"])
        assert ns["select"] is select
        assert "SyncWidget" in ns
        assert ns["SyncWidget"].__tablename__ == "sync_widget"
        assert "SyncWidget" in captured["banner"]
    finally:
        sys.modules.pop(mod_name, None)


def test_shell_async_config_discovers_models_and_selects_bind_key(
    cli_runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify shell works with SQLAlchemyAsyncConfig and --bind-key selection."""
    from advanced_alchemy.config import SQLAlchemyAsyncConfig

    monkeypatch.syspath_prepend(str(tmp_path))
    mod_name = f"{MODULE_PREFIX}async_shell_{uuid.uuid4().hex[:8]}"
    module_file = tmp_path / f"{mod_name}.py"
    module_file.write_text(
        """
from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from advanced_alchemy.config import SQLAlchemyAsyncConfig


class AsyncShellBase(DeclarativeBase):
    pass


class AsyncOrder(AsyncShellBase):
    __tablename__ = "async_order"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20))


primary_config = SQLAlchemyAsyncConfig(
    connection_string="sqlite+aiosqlite:///:memory:",
    bind_key="primary",
)
analytics_config = SQLAlchemyAsyncConfig(
    connection_string="sqlite+aiosqlite:///:memory:",
    bind_key="analytics",
    metadata=AsyncShellBase.metadata,
)
configs = [primary_config, analytics_config]
""".strip(),
        encoding="utf-8",
    )

    captured: dict[str, Any] = {}
    cli = add_migration_commands()
    try:
        with patch("code.InteractiveConsole", _make_fake_console(captured)):
            result = cli_runner.invoke(
                cli,
                ["--config", f"{mod_name}:configs", "shell", "--bind-key", "analytics", "--plain"],
            )

        assert result.exit_code == 0, result.output
        ns = captured["locals"]
        assert isinstance(ns["config"], SQLAlchemyAsyncConfig)
        assert ns["config"].bind_key == "analytics"
        assert isinstance(ns["engine"], AsyncEngine)
        assert "AsyncOrder" in ns
        assert "bind: analytics" in captured["banner"]
    finally:
        sys.modules.pop(mod_name, None)


def test_shell_uses_ipython_when_available_and_plain_overrides(
    cli_runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify IPython is used when installed unless --plain is specified."""
    from advanced_alchemy.config import SQLAlchemySyncConfig

    class LocalBase(DeclarativeBase):
        pass

    class LocalItem(LocalBase):
        __tablename__ = "local_item_shell_test"
        id: Mapped[int] = mapped_column(primary_key=True)
        label: Mapped[str] = mapped_column(String(40))

    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", metadata=LocalBase.metadata)
    fake_ipython = types.ModuleType("IPython")
    start_ipython_mock = MagicMock()
    setattr(fake_ipython, "start_ipython", start_ipython_mock)
    monkeypatch.setitem(sys.modules, "IPython", fake_ipython)

    cli = add_migration_commands()
    result = cli_runner.invoke(cli, ["shell"], obj={"configs": [config]})
    assert result.exit_code == 0, result.output
    start_ipython_mock.assert_called_once()
    call_kwargs = start_ipython_mock.call_args.kwargs
    assert call_kwargs["argv"] == []
    assert call_kwargs["user_ns"]["LocalItem"] is LocalItem
    assert call_kwargs["user_ns"]["select"] is select

    start_ipython_mock.reset_mock()
    captured: dict[str, Any] = {}
    with patch("code.InteractiveConsole", _make_fake_console(captured)):
        result_plain = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result_plain.exit_code == 0, result_plain.output
    start_ipython_mock.assert_not_called()
    assert captured["locals"]["LocalItem"] is LocalItem


def test_shell_falls_back_to_interactive_console_when_ipython_missing(
    cli_runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify shell falls back cleanly to code.InteractiveConsole if IPython is not installed."""
    from advanced_alchemy.config import SQLAlchemySyncConfig

    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    monkeypatch.setitem(sys.modules, "IPython", None)
    captured: dict[str, Any] = {}
    cli = add_migration_commands()

    with patch("code.InteractiveConsole", _make_fake_console(captured)):
        result = cli_runner.invoke(cli, ["shell"], obj={"configs": [config]})

    assert result.exit_code == 0, result.output
    assert captured["locals"]["config"] is config


def test_shell_discovers_schema_qualified_models_and_isolates_binds(cli_runner: CliRunner) -> None:
    """Verify schema-qualified models are discovered without leaking same-named tables from other binds."""
    from advanced_alchemy.base import metadata_registry
    from advanced_alchemy.config import SQLAlchemySyncConfig

    class BillingBase(DeclarativeBase):
        pass

    class BillingInvoice(BillingBase):
        __tablename__ = "invoice"
        __table_args__ = {"schema": "billing"}
        id: Mapped[int] = mapped_column(primary_key=True)

    class OtherBindBase(DeclarativeBase):
        pass

    class OtherInvoice(OtherBindBase):
        __tablename__ = "invoice"
        id: Mapped[int] = mapped_column(primary_key=True)

    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", metadata=BillingBase.metadata)
    captured: dict[str, Any] = {}
    cli = add_migration_commands()

    with patch("code.InteractiveConsole", _make_fake_console(captured)):
        result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result.exit_code == 0, result.output
    assert captured["locals"]["BillingInvoice"] is BillingInvoice
    assert "OtherInvoice" not in captured["locals"]

    unregistered_key = f"unregistered_bind_{uuid.uuid4().hex[:8]}"
    bare_config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", metadata=BillingBase.metadata)
    bare_config.metadata = None
    bare_config.bind_key = unregistered_key
    captured_bare: dict[str, Any] = {}
    with patch("code.InteractiveConsole", _make_fake_console(captured_bare)):
        bare_result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [bare_config]})

    assert bare_result.exit_code == 0, bare_result.output
    assert unregistered_key not in metadata_registry


def test_shell_disposes_routing_session_maker_pools_on_exit(cli_runner: CliRunner) -> None:
    """Verify both sync and async routing session maker pools are disposed when the shell exits."""
    from advanced_alchemy.config import RoutingConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
    from advanced_alchemy.routing import RoutingAsyncSessionMaker, RoutingSyncSessionMaker

    sync_config = SQLAlchemySyncConfig(
        routing_config=RoutingConfig(
            engines={
                "default": ["sqlite:///:memory:"],
                "read": ["sqlite:///:memory:"],
            }
        )
    )
    async_config = SQLAlchemyAsyncConfig(
        routing_config=RoutingConfig(
            engines={
                "default": ["sqlite+aiosqlite:///:memory:"],
                "read": ["sqlite+aiosqlite:///:memory:"],
            }
        )
    )
    cli = add_migration_commands()

    sync_captured: dict[str, Any] = {}
    with (
        patch.object(
            RoutingSyncSessionMaker, "close_all", wraps=RoutingSyncSessionMaker.close_all, autospec=True
        ) as sync_close,
        patch("code.InteractiveConsole", _make_fake_console(sync_captured)),
    ):
        sync_result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [sync_config]})

    assert sync_result.exit_code == 0, sync_result.output
    assert isinstance(sync_captured["locals"]["session_maker"], RoutingSyncSessionMaker)
    sync_close.assert_called_once()

    async_captured: dict[str, Any] = {}
    async_close_calls: list[RoutingAsyncSessionMaker] = []
    original_async_close = RoutingAsyncSessionMaker.close_all

    async def _tracked_async_close(self: RoutingAsyncSessionMaker) -> None:
        async_close_calls.append(self)
        await original_async_close(self)

    with (
        patch.object(RoutingAsyncSessionMaker, "close_all", _tracked_async_close),
        patch("code.InteractiveConsole", _make_fake_console(async_captured)),
    ):
        async_result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [async_config]})

    assert async_result.exit_code == 0, async_result.output
    assert isinstance(async_captured["locals"]["session_maker"], RoutingAsyncSessionMaker)
    assert async_close_calls == [async_captured["locals"]["session_maker"]]


def test_shell_disposes_engine_when_session_maker_creation_fails(cli_runner: CliRunner) -> None:
    """Verify engine is disposed even if create_session_maker() raises before launch."""
    from advanced_alchemy.config import SQLAlchemyAsyncConfig

    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    dispose_calls = 0
    original_dispose = AsyncEngine.dispose

    async def _tracked_dispose(self: AsyncEngine, close: bool = True) -> None:
        nonlocal dispose_calls
        dispose_calls += 1
        await original_dispose(self, close=close)

    def _boom() -> Any:
        msg = "session maker init failed"
        raise RuntimeError(msg)

    cli = add_migration_commands()
    with (
        patch.object(AsyncEngine, "dispose", _tracked_dispose),
        patch.object(config, "create_session_maker", _boom),
    ):
        result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result.exit_code != 0
    assert dispose_calls == 1


def test_shell_import_option_discovers_unimported_models(
    cli_runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify --import loads model modules not imported by the config module."""
    monkeypatch.syspath_prepend(str(tmp_path))
    uid = uuid.uuid4().hex[:8]
    base_mod = f"{MODULE_PREFIX}shell_base_{uid}"
    cfg_mod = f"{MODULE_PREFIX}shell_cfg_{uid}"
    models_mod = f"{MODULE_PREFIX}shell_models_{uid}"

    (tmp_path / f"{base_mod}.py").write_text(
        "from sqlalchemy.orm import DeclarativeBase\nclass ShellBase(DeclarativeBase):\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / f"{cfg_mod}.py").write_text(
        f"from advanced_alchemy.config import SQLAlchemySyncConfig\n"
        f"from {base_mod} import ShellBase\n"
        f"alchemy_config = SQLAlchemySyncConfig(connection_string='sqlite:///:memory:', metadata=ShellBase.metadata)\n",
        encoding="utf-8",
    )
    (tmp_path / f"{models_mod}.py").write_text(
        f"from sqlalchemy import String\n"
        f"from sqlalchemy.orm import Mapped, mapped_column\n"
        f"from {base_mod} import ShellBase\n"
        f"class LazyShellItem(ShellBase):\n"
        f"    __tablename__ = 'lazy_shell_item'\n"
        f"    id: Mapped[int] = mapped_column(primary_key=True)\n"
        f"    title: Mapped[str] = mapped_column(String(50))\n",
        encoding="utf-8",
    )

    captured_without: dict[str, Any] = {}
    captured_with: dict[str, Any] = {}
    cli = add_migration_commands()
    try:
        with patch("code.InteractiveConsole", _make_fake_console(captured_without)):
            res_without = cli_runner.invoke(cli, ["--config", f"{cfg_mod}:alchemy_config", "shell", "--plain"])
        assert res_without.exit_code == 0, res_without.output
        assert "LazyShellItem" not in captured_without["locals"]
        assert "--import" in captured_without["banner"]

        with patch("code.InteractiveConsole", _make_fake_console(captured_with)):
            res_with = cli_runner.invoke(
                cli,
                ["--config", f"{cfg_mod}:alchemy_config", "shell", "--plain", "--import", models_mod],
            )
        assert res_with.exit_code == 0, res_with.output
        assert "LazyShellItem" in captured_with["locals"]
        assert "LazyShellItem" in captured_with["banner"]

        res_bad = cli_runner.invoke(
            cli,
            ["--config", f"{cfg_mod}:alchemy_config", "shell", "--plain", "-i", "nonexistent_shell_mod_xyz"],
        )
        assert res_bad.exit_code == 1
        assert "Error importing module" in res_bad.output
    finally:
        for mod in (models_mod, cfg_mod, base_mod):
            sys.modules.pop(mod, None)


def test_shell_async_file_config_uses_null_pool_and_supports_run_and_multi_loop(
    cli_runner: CliRunner,
    tmp_path: Path,
) -> None:
    """Verify non-memory async configs use NullPool and support both run() and repeated asyncio.run() calls."""
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.pool import NullPool

    from advanced_alchemy.config import SQLAlchemyAsyncConfig

    db_file = tmp_path / "shell_async.db"
    config = SQLAlchemyAsyncConfig(connection_string=f"sqlite+aiosqlite:///{db_file}")
    results: list[Any] = []

    class _RunningConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            self._locals = locals

        def interact(self, banner: str = "") -> None:
            assert "run" in self._locals
            assert "run" in banner
            assert isinstance(self._locals["engine"].sync_engine.pool, NullPool)

            async def _ping() -> int:
                async with self._locals["get_session"]() as session:
                    return int((await session.execute(text("SELECT 1"))).scalar_one())

            results.append(self._locals["run"](_ping()))
            results.append(self._locals["run"](_ping()))
            results.append(asyncio.run(_ping()))
            results.append(asyncio.run(_ping()))

    cli = add_migration_commands()
    with patch("code.InteractiveConsole", _RunningConsole):
        result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result.exit_code == 0, result.output
    assert results == [1, 1, 1, 1]


def test_shell_prepare_config_clears_queue_pool_options(tmp_path: Path) -> None:
    """Verify _prepare_shell_config clears QueuePool-only options when switching to NullPool."""
    from sqlalchemy.pool import NullPool

    from advanced_alchemy.cli import _prepare_shell_config  # pyright: ignore[reportPrivateUsage]
    from advanced_alchemy.config import EngineConfig, SQLAlchemyAsyncConfig
    from advanced_alchemy.utils.dataclass import Empty

    db_file = tmp_path / "pooled.db"
    config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_file}",
        engine_config=EngineConfig(pool_size=5, max_overflow=10, pool_timeout=30, pool_use_lifo=True),
    )
    prepared = _prepare_shell_config(config)
    assert prepared.engine_config.poolclass is NullPool
    assert prepared.engine_config.pool_size is Empty
    assert prepared.engine_config.max_overflow is Empty
    assert prepared.engine_config.pool_timeout is Empty
    assert prepared.engine_config.pool_use_lifo is Empty

    engine = prepared.get_engine()
    assert isinstance(engine.sync_engine.pool, NullPool)


def test_shell_prepare_config_respects_explicit_pool_and_memory_replica(tmp_path: Path) -> None:
    """Verify _prepare_shell_config skips NullPool for prebuilt pools and in-memory SQLite replicas."""
    from sqlalchemy.pool import StaticPool

    from advanced_alchemy.cli import _prepare_shell_config  # pyright: ignore[reportPrivateUsage]
    from advanced_alchemy.config import EngineConfig, SQLAlchemyAsyncConfig
    from advanced_alchemy.config.routing import RoutingConfig
    from advanced_alchemy.utils.dataclass import Empty

    db_file = tmp_path / "primary.db"
    prebuilt_pool = StaticPool(MagicMock())
    pool_cfg = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{db_file}",
        engine_config=EngineConfig(pool=prebuilt_pool),
    )
    assert _prepare_shell_config(pool_cfg).engine_config.poolclass is Empty

    routing_cfg = SQLAlchemyAsyncConfig(
        routing_config=RoutingConfig(
            engines={
                "default": [f"sqlite+aiosqlite:///{db_file}"],
                "read": ["sqlite+aiosqlite:///:memory:"],
            }
        )
    )
    assert _prepare_shell_config(routing_cfg).engine_config.poolclass is Empty


def test_shell_routing_reuses_primary_engine_and_handles_cross_loop_dispose(
    cli_runner: CliRunner,
    tmp_path: Path,
) -> None:
    """Verify shell exposes RoutingAsyncSessionMaker.primary_engine and disposes every engine safely."""
    from advanced_alchemy.config import SQLAlchemyAsyncConfig
    from advanced_alchemy.config.routing import RoutingConfig

    primary_db = tmp_path / "primary_route.db"
    replica_db = tmp_path / "replica_route.db"
    config = SQLAlchemyAsyncConfig(
        routing_config=RoutingConfig(
            engines={
                "default": [f"sqlite+aiosqlite:///{primary_db}"],
                "read": [f"sqlite+aiosqlite:///{replica_db}"],
            }
        )
    )
    dispose_calls: list[tuple[int, bool]] = []
    seen_engine_ids: list[int] = []
    original_dispose = AsyncEngine.dispose

    async def _flaky_dispose(self: AsyncEngine, close: bool = True) -> None:
        dispose_calls.append((id(self), close))
        if close:
            msg = "Event loop is closed"
            raise RuntimeError(msg)
        await original_dispose(self, close=False)

    class _InspectConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            self._locals = locals

        def interact(self, banner: str = "") -> None:
            sm = self._locals["session_maker"]
            assert self._locals["engine"] is sm.primary_engine
            seen_engine_ids.extend(id(eng) for engines in sm.engines.values() for eng in engines)

    cli = add_migration_commands()
    with (
        patch.object(AsyncEngine, "dispose", _flaky_dispose),
        patch("code.InteractiveConsole", _InspectConsole),
    ):
        result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result.exit_code == 0, result.output
    assert len(seen_engine_ids) == 2
    for engine_id in seen_engine_ids:
        assert (engine_id, True) in dispose_calls
        assert (engine_id, False) in dispose_calls


def test_shell_run_helper_rejects_active_event_loop_and_closes_coro(cli_runner: CliRunner) -> None:
    """Verify shell run(coro) closes the coroutine and raises clearly inside an already-running loop."""
    import asyncio

    from advanced_alchemy.config import SQLAlchemyAsyncConfig

    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    observed_error: list[str] = []

    class _RunningLoopConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            self._locals = locals

        def interact(self, banner: str = "") -> None:
            async def _inner() -> int:
                return 42

            async def _caller() -> None:
                coro = _inner()
                with pytest.raises(RuntimeError, match="use 'await' directly") as exc_info:
                    self._locals["run"](coro)
                observed_error.append(str(exc_info.value))
                assert coro.cr_frame is None

            asyncio.run(_caller())

    cli = add_migration_commands()
    with patch("code.InteractiveConsole", _RunningLoopConsole):
        result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result.exit_code == 0, result.output
    assert observed_error


def test_shell_help_and_ipython_discoverability_banner(
    cli_runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify shell help and fallback banner advertise advanced-alchemy[shell] unless --plain is set."""
    from advanced_alchemy.config import SQLAlchemySyncConfig

    cli = add_migration_commands()
    help_result = cli_runner.invoke(cli, ["shell", "--help"])
    assert help_result.exit_code == 0, help_result.output
    assert "advanced-alchemy[shell]" in help_result.output

    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    monkeypatch.setitem(sys.modules, "IPython", None)
    captured_banners: list[str] = []

    class _BannerConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            self._locals = locals

        def interact(self, banner: str = "") -> None:
            captured_banners.append(banner)

    with patch("code.InteractiveConsole", _BannerConsole):
        fallback_result = cli_runner.invoke(cli, ["shell"], obj={"configs": [config]})
        plain_result = cli_runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert fallback_result.exit_code == 0, fallback_result.output
    assert plain_result.exit_code == 0, plain_result.output
    assert len(captured_banners) == 2
    assert "advanced-alchemy[shell]" in captured_banners[0]
    assert "advanced-alchemy[shell]" not in captured_banners[1]


@pytest.mark.parametrize(
    ("connection_string", "expected"),
    [
        (None, False),
        ("", False),
        ("sqlite://", True),
        ("sqlite+pysqlite://", True),
        ("sqlite+aiosqlite://", True),
        ("sqlite:///:memory:", True),
        ("sqlite:///file:mem?mode=memory&cache=shared", True),
        ("sqlite:///tmp/mode=memory_notes.db", False),
        ("postgresql+asyncpg://user:pass@localhost/db", False),
        ("not-a-valid-url", False),
    ],
)
def test_is_in_memory_sqlite_url_uses_make_url(connection_string: str | None, expected: bool) -> None:
    """Verify _is_in_memory_sqlite_url accurately classifies SQLite memory vs file/invalid URLs."""
    from advanced_alchemy.cli import _is_in_memory_sqlite_url  # pyright: ignore[reportPrivateUsage]

    assert _is_in_memory_sqlite_url(connection_string) is expected


def test_shell_import_error_disposes_engine_and_exits_cleanly(cli_runner: CliRunner) -> None:
    """Verify shell disposes resources cleanly if --import fails."""
    from advanced_alchemy.config import SQLAlchemySyncConfig

    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    cli = add_migration_commands()
    result = cli_runner.invoke(cli, ["shell", "--import", "nonexistent_aa_shell_mod_xyz"], obj={"configs": [config]})
    assert result.exit_code != 0
    assert "No module named" in result.output or isinstance(result.exception, ModuleNotFoundError)


@pytest.mark.parametrize("template_name", ["asyncio", "sync"])
def test_alembic_env_templates_omit_deprecated_future_flag(template_name: str) -> None:
    """Verify Alembic env.py templates do not pass removed/deprecated future=True."""
    template_path = Path(__file__).parents[2] / "advanced_alchemy" / "alembic" / "templates" / template_name / "env.py"
    contents = template_path.read_text(encoding="utf-8")
    assert "future=True" not in contents


@pytest.mark.parametrize("template_name", ["asyncio", "sync"])
def test_alembic_script_templates_omit_autocommit_block(template_name: str) -> None:
    """Verify Alembic script.py.mako templates do not wrap migrations in autocommit_block()."""
    template_path = (
        Path(__file__).parents[2] / "advanced_alchemy" / "alembic" / "templates" / template_name / "script.py.mako"
    )
    contents = template_path.read_text(encoding="utf-8")
    assert "autocommit_block" not in contents
    assert "schema_upgrades()" in contents
    assert "data_upgrades()" in contents
    assert "data_downgrades()" in contents
    assert "schema_downgrades()" in contents

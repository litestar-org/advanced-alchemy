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
    ("missing_name", "expected_package", "intercept_utils"),
    [
        ("rich", "rich", False),
        ("rich.console", "rich", True),
        ("rich_click", "rich-click", True),
    ],
)
def test_litestar_cli_database_group_missing_optional_dependency(
    missing_name: str,
    expected_package: str,
    intercept_utils: bool,
) -> None:
    """Litestar database_group reports missing Litestar CLI packages via MissingDependencyException."""
    pytest.importorskip("litestar")
    quoted_package = repr(expected_package)
    script = (
        "import builtins, importlib\n"
        "from litestar.exceptions import MissingDependencyException\n"
        "from advanced_alchemy.exceptions import MissingDependencyError\n"
        f"missing_name = {missing_name!r}\n"
        f"intercept_utils = {intercept_utils!r}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if intercept_utils and name == 'litestar.cli._utils':\n"
        "        raise ModuleNotFoundError(f'No module named {missing_name!r}', name=missing_name)\n"
        "    if not intercept_utils and name.split('.', 1)[0] == missing_name:\n"
        "        raise ModuleNotFoundError(f'No module named {name!r}', name=name)\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "cli_mod = importlib.import_module('advanced_alchemy.extensions.litestar.cli')\n"
        "try:\n"
        "    _ = cli_mod.database_group\n"
        "except MissingDependencyException as exc:\n"
        "    assert not isinstance(exc, MissingDependencyError)\n"
        "    msg = str(exc)\n"
        f"    assert {quoted_package!r} in msg, msg\n"
        "    assert 'litestar[cli]' in msg, msg\n"
        f"    assert 'pip install {expected_package}' in msg, msg\n"
        "    assert \"'click'\" not in msg, msg\n"
        "else:\n"
        "    raise AssertionError('Expected MissingDependencyException')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_subprocess_env(),
    )
    assert result.returncode == 0, result.stderr


def test_litestar_cli_database_group_missing_click_in_litestar_utils() -> None:
    """Litestar database_group raises MissingDependencyError when litestar.cli._utils lacks click."""
    pytest.importorskip("litestar")
    script = (
        "import builtins, importlib\n"
        "from advanced_alchemy.exceptions import MissingDependencyError\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name == 'litestar.cli._utils':\n"
        "        raise ModuleNotFoundError(\"No module named 'click'\", name='click')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "cli_mod = importlib.import_module('advanced_alchemy.extensions.litestar.cli')\n"
        "try:\n"
        "    _ = cli_mod.database_group\n"
        "except MissingDependencyError as exc:\n"
        "    msg = str(exc)\n"
        "    assert 'pip install click' in msg, msg\n"
        "    assert 'pip install advanced-alchemy[cli]' in msg, msg\n"
        "else:\n"
        "    raise AssertionError('Expected MissingDependencyError')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_subprocess_env(),
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("target_module", "exc_expr", "expected_msg"),
    [
        ("advanced_alchemy.cli", "ImportError('broken cli helper')", "broken cli helper"),
        (
            "litestar.cli._utils",
            "ImportError('cannot import LitestarGroup', name='litestar.cli._utils')",
            "cannot import LitestarGroup",
        ),
        (
            "litestar.cli._utils",
            "ImportError('cannot import Console', name='rich')",
            "cannot import Console",
        ),
        (
            "litestar.cli._utils",
            "ModuleNotFoundError(\"No module named 'litestar.cli._utils'\", name='litestar.cli._utils')",
            "litestar.cli._utils",
        ),
    ],
)
def test_litestar_cli_database_group_propagates_unrelated_import_errors(
    target_module: str,
    exc_expr: str,
    expected_msg: str,
) -> None:
    """Unrelated ImportError and internal ModuleNotFoundError propagate without remapping."""
    pytest.importorskip("litestar")
    script = (
        "import builtins, importlib\n"
        "from litestar.exceptions import MissingDependencyException\n"
        "from advanced_alchemy.exceptions import MissingDependencyError\n"
        f"target_module = {target_module!r}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name == target_module:\n"
        f"        raise {exc_expr}\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "cli_mod = importlib.import_module('advanced_alchemy.extensions.litestar.cli')\n"
        "try:\n"
        "    _ = cli_mod.database_group\n"
        "except ImportError as exc:\n"
        "    assert not isinstance(exc, (MissingDependencyError, MissingDependencyException)), type(exc)\n"
        f"    assert {expected_msg!r} in str(exc), str(exc)\n"
        "else:\n"
        "    raise AssertionError('Expected ImportError')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_subprocess_env(),
    )
    assert result.returncode == 0, result.stderr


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
    class FakeConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            captured["locals"] = locals

        def interact(self, banner: str = "") -> None:
            captured["banner"] = banner

    return FakeConsole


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

    class RunningConsole:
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
    with patch("code.InteractiveConsole", RunningConsole):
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

    class InspectConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            self._locals = locals

        def interact(self, banner: str = "") -> None:
            sm = self._locals["session_maker"]
            assert self._locals["engine"] is sm.primary_engine
            seen_engine_ids.extend(id(eng) for engines in sm.engines.values() for eng in engines)

    cli = add_migration_commands()
    with (
        patch.object(AsyncEngine, "dispose", _flaky_dispose),
        patch("code.InteractiveConsole", InspectConsole),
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

    class RunningLoopConsole:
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
    with patch("code.InteractiveConsole", RunningLoopConsole):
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

    rich_click_mod = sys.modules.get("rich_click")
    if rich_click_mod is not None:
        monkeypatch.setattr(rich_click_mod.rich_click, "TEXT_MARKUP", "rich")
        rich_help_result = cli_runner.invoke(cli, ["shell", "--help"])
        assert rich_help_result.exit_code == 0, rich_help_result.output
        assert "advanced-alchemy[shell]" in rich_help_result.output

    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    monkeypatch.setitem(sys.modules, "IPython", None)
    captured_banners: list[str] = []

    class BannerConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            self._locals = locals

        def interact(self, banner: str = "") -> None:
            captured_banners.append(banner)

    with patch("code.InteractiveConsole", BannerConsole):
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


def _repo_root() -> str:
    return str(Path(__file__).parents[2])


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    repo = _repo_root()
    env["PYTHONPATH"] = f"{repo}{os.pathsep}{existing}" if existing else repo
    return env


def test_cli_without_click_exits_with_install_hint(tmp_path: Path) -> None:
    """Running python -m advanced_alchemy without click prints guidance and exits 1 without a traceback."""
    script = (
        "import builtins, runpy\n"
        "blocked = {'click', 'rich', 'rich_click'}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] in blocked:\n"
        "        raise ModuleNotFoundError(f'No module named {name!r}')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "runpy.run_module('advanced_alchemy', run_name='__main__')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=_subprocess_env(),
        check=False,
    )
    assert result.returncode == 1
    assert "Package 'click'" in result.stderr
    assert "pip install advanced-alchemy[cli]" in result.stderr
    assert "pip install click" in result.stderr
    assert "Traceback" not in result.stderr
    assert "Traceback" not in result.stdout


@pytest.mark.parametrize(
    ("cli_args", "stdin_data", "expected_substrings", "mock_method"),
    [
        (
            ["--config", "tests.unit.fixtures.configs", "show-config"],
            None,
            ("Migration Configurations", "Migration Enabled"),
            None,
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "show-current-revision"],
            None,
            ("Listing current revision",),
            "current",
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "upgrade", "--no-prompt"],
            None,
            ("Starting database upgrade process",),
            "upgrade",
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "upgrade"],
            "y\n",
            ("Starting database upgrade process",),
            "upgrade",
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "make-migrations"],
            "init\n",
            ("Starting database upgrade process",),
            "revision",
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "drop-all", "--no-prompt"],
            None,
            ("Dropping all tables from the database",),
            None,
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "dump-data", "--table", "test_table", "--dir", "{tmp_dir}"],
            None,
            ("Data dump complete",),
            None,
        ),
        (
            ["show-current-revision"],
            None,
            ("Error: No Advanced Alchemy config found.", "[tool.advanced-alchemy]"),
            None,
        ),
    ],
    ids=[
        "show-config",
        "show-current-revision",
        "upgrade-no-prompt",
        "upgrade-confirm",
        "make-migrations-prompt",
        "drop-all-no-prompt",
        "dump-data",
        "missing-config-error",
    ],
)
def test_cli_with_click_only_runs_without_rich(
    tmp_path: Path,
    cli_args: list[str],
    stdin_data: str | None,
    expected_substrings: tuple[str, ...],
    mock_method: str | None,
) -> None:
    """With click installed and rich/rich_click blocked, CLI commands run with plain-text output."""
    resolved_args = [arg.format(tmp_dir=str(tmp_path)) for arg in cli_args]
    script = (
        "import builtins, os, sys\n"
        "from unittest.mock import patch\n"
        "os.environ['ALCHEMY_CONFIG'] = ''\n"
        "blocked = {'rich', 'rich_click'}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] in blocked:\n"
        "        raise ModuleNotFoundError(f'No module named {name!r}')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "from click.testing import CliRunner\n"
        "from advanced_alchemy.cli import add_migration_commands\n"
        "from advanced_alchemy.utils import cli_tools\n"
        "assert not cli_tools._RICH_CLICK_AVAILABLE\n"
        "cli = add_migration_commands()\n"
        "assert isinstance(cli, cli_tools.AliasedGroup)\n"
        "runner = CliRunner()\n"
        f"args = {resolved_args!r}\n"
        f"stdin_data = {stdin_data!r}\n"
        f"mock_method = {mock_method!r}\n"
        "if mock_method is not None:\n"
        "    with patch('advanced_alchemy.alembic.commands.AlembicCommands') as mock_alembic:\n"
        "        res = runner.invoke(cli, args, input=stdin_data)\n"
        "        assert getattr(mock_alembic.return_value, mock_method).called, res.output\n"
        "else:\n"
        "    res = runner.invoke(cli, args, input=stdin_data)\n"
        "assert 'rich' not in sys.modules\n"
        "assert 'rich_click' not in sys.modules\n"
        "print(res.output, end='')\n"
        "expected_code = 1 if args == ['show-current-revision'] else 0\n"
        "assert res.exit_code == expected_code, f'exit={res.exit_code} exc={res.exception!r} out={res.output}'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=_subprocess_env(),
        check=False,
    )
    assert result.returncode == 0, f"stderr={result.stderr}\nstdout={result.stdout}"
    missing = [text for text in expected_substrings if text not in result.stdout]
    assert not missing, f"missing={missing}\nstdout={result.stdout}"
    leaked_tags = [tag for tag in ("[yellow]", "[red]", "[blue]", "[bold]", "[/]") if tag in result.stdout]
    assert not leaked_tags, f"leaked_tags={leaked_tags}\nstdout={result.stdout}"


def test_cli_with_click_and_rich_uses_rich_without_rich_click(tmp_path: Path) -> None:
    """With click and rich installed and rich_click blocked, AliasedGroup uses real rich output."""
    script = (
        "import builtins, sys\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] == 'rich_click':\n"
        "        raise ModuleNotFoundError('No module named rich_click')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "from click.testing import CliRunner\n"
        "from advanced_alchemy import typing as aa_typing\n"
        "from advanced_alchemy.cli import add_migration_commands\n"
        "from advanced_alchemy.utils import cli_tools\n"
        "assert not cli_tools._RICH_CLICK_AVAILABLE\n"
        "assert aa_typing.get_rich_console.__module__.startswith('rich')\n"
        "assert aa_typing.RichTable.__module__.startswith('rich')\n"
        "cli = add_migration_commands()\n"
        "assert isinstance(cli, cli_tools.AliasedGroup)\n"
        "res = CliRunner().invoke(cli, ['--config', 'tests.unit.fixtures.configs', 'show-config'])\n"
        "assert res.exit_code == 0, res.output\n"
        "assert 'Migration Configurations' in res.output\n"
        "assert 'rich_click' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=_subprocess_env(),
        check=False,
    )
    assert result.returncode == 0, f"stderr={result.stderr}\nstdout={result.stdout}"


@pytest.mark.parametrize(
    ("text", "markup", "expected"),
    [
        ("[red]Error[/]", True, "Error\n"),
        ("[bold red]Warning[/]", True, "Warning\n"),
        ("[dim cyan](async-capable)[/]", True, "(async-capable)\n"),
        (r"\[tool.advanced-alchemy]", True, "[tool.advanced-alchemy]\n"),
        ("[123]", True, "[123]\n"),
        ("[]", True, "[]\n"),
        (r"\\[red]hi[/]", True, "\\hi\n"),
        ("[red]raw[/]", False, "[red]raw[/]\n"),
    ],
)
def test_console_like_print_markup_handling(
    capsys: pytest.CaptureFixture[str],
    text: str,
    markup: bool,
    expected: str,
) -> None:
    """ConsoleLike.print strips Rich markup when enabled and preserves literals and markup=False."""
    from advanced_alchemy.typing import ConsoleLike

    ConsoleLike().print(text, markup=markup)
    assert capsys.readouterr().out == expected


@pytest.mark.parametrize(
    ("title", "characters", "expected"),
    [
        ("[yellow]Listing[/]", "-", "--- Listing ---\n"),
        ("", "-", f"{'-' * 40}\n"),
        ("", "=", f"{'=' * 40}\n"),
    ],
)
def test_console_like_rule(
    capsys: pytest.CaptureFixture[str],
    title: str,
    characters: str,
    expected: str,
) -> None:
    """ConsoleLike.rule formats titled and untitled rules cleanly."""
    from advanced_alchemy.typing import ConsoleLike

    ConsoleLike().rule(title, characters=characters)
    assert capsys.readouterr().out == expected


def test_table_like_renders_aligned_columns() -> None:
    """TableLike formats optional titles, headers, dividers, and padded rows."""
    from advanced_alchemy.typing import TableLike

    assert str(TableLike()) == ""
    assert str(TableLike(title="Empty")) == "Empty"

    table = TableLike("Name", title="Configs")
    table.add_column("Path")
    table.add_row("default", "migrations")
    table.add_row("analytics", "migrations_analytics", "extra")
    lines = str(table).splitlines()
    assert lines[0] == "Configs"
    assert lines[1] == "Name       Path"
    assert lines[2] == "---------  --------------------  -----"
    assert lines[3] == "default    migrations"
    assert lines[4] == "analytics  migrations_analytics  extra"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("[tool.advanced-alchemy]", r"\[tool.advanced-alchemy]"),
        ("[red]", r"\[red]"),
        (r"foo\[bar]", r"foo\\\[bar]"),
        ("trailing\\", "trailing\\\\"),
        ("plain text", "plain text"),
    ],
)
def test_rich_escape_stub_and_roundtrip(raw: str, expected: str) -> None:
    """_rich_escape_stub escapes brackets and trailing backslashes and round-trips through _strip_rich_markup."""
    from advanced_alchemy.typing import _rich_escape_stub, _strip_rich_markup

    assert _rich_escape_stub(raw) == expected
    if not raw.endswith("\\"):
        assert _strip_rich_markup(expected) == raw


@pytest.mark.parametrize(
    ("responses", "default", "expected"),
    [
        (["y"], ..., True),
        (["n"], ..., False),
        (["maybe", "yes"], ..., True),
        ([""], True, True),
        ([""], False, False),
    ],
)
def test_confirm_like_without_click(
    monkeypatch: pytest.MonkeyPatch,
    responses: list[str],
    default: Any,
    expected: bool,
) -> None:
    """ConfirmLike.ask falls back to stdlib input() when click is unavailable."""
    import builtins

    from advanced_alchemy.typing import ConfirmLike

    real_import = builtins.__import__

    def block_click(name: str, *args: object, **kwargs: object) -> object:
        if name.split(".", 1)[0] == "click":
            raise ImportError("no click")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    answers = iter(responses)
    monkeypatch.setattr(builtins, "__import__", block_click)
    monkeypatch.setattr(builtins, "input", lambda _prompt: next(answers))
    assert ConfirmLike.ask("[bold]Continue?[/]", default=default) is expected


@pytest.mark.parametrize(
    ("response", "default", "expected"),
    [
        ("init", ..., "init"),
        ("", "default-msg", "default-msg"),
    ],
)
def test_prompt_like_without_click(
    monkeypatch: pytest.MonkeyPatch,
    response: str,
    default: Any,
    expected: str,
) -> None:
    """PromptLike.ask falls back to stdlib input() when click is unavailable."""
    import builtins

    from advanced_alchemy.typing import PromptLike

    real_import = builtins.__import__

    def block_click(name: str, *args: object, **kwargs: object) -> object:
        if name.split(".", 1)[0] == "click":
            raise ImportError("no click")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", block_click)
    monkeypatch.setattr(builtins, "input", lambda _prompt: response)
    assert PromptLike.ask("[bold]Message[/]", default=default) == expected


def test_confirm_and_prompt_like_delegate_to_click(monkeypatch: pytest.MonkeyPatch) -> None:
    """ConfirmLike.ask and PromptLike.ask strip markup and delegate to click when available."""
    from advanced_alchemy.typing import ConfirmLike, PromptLike

    confirm_mock = MagicMock(return_value=True)
    prompt_mock = MagicMock(return_value="entered")
    monkeypatch.setattr(click, "confirm", confirm_mock)
    monkeypatch.setattr(click, "prompt", prompt_mock)

    assert ConfirmLike.ask("[red]Drop tables?[/]", default=False) is True
    confirm_mock.assert_called_once_with("Drop tables?", default=False)
    assert PromptLike.ask("[yellow]Message[/]") == "entered"
    prompt_mock.assert_called_once_with("Message", default=None)


def test_typing_and_legacy_typing_lazy_forward_cli_shims() -> None:
    """advanced_alchemy.typing and _typing lazily expose CLI flags and fallback shims without importing rich/click."""
    script = (
        "import builtins, sys\n"
        "blocked = {'click', 'rich', 'rich_click'}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] in blocked:\n"
        "        raise ModuleNotFoundError(f'No module named {name!r}')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "import advanced_alchemy._typing as legacy\n"
        "import advanced_alchemy.typing as typing_mod\n"
        "for mod in ('click', 'rich', 'rich_click'):\n"
        "    assert mod not in sys.modules\n"
        "for flag in ('CLICK_INSTALLED', 'RICH_INSTALLED', 'RICH_CLICK_INSTALLED'):\n"
        "    assert getattr(legacy, flag) is getattr(typing_mod, flag)\n"
        "assert legacy.RichConsole is typing_mod.ConsoleLike\n"
        "assert legacy.RichTable is typing_mod.TableLike\n"
        "assert legacy.RichConfirm is typing_mod.ConfirmLike\n"
        "assert legacy.RichPrompt is typing_mod.PromptLike\n"
        "assert isinstance(legacy.get_rich_console(), typing_mod.ConsoleLike)\n"
        "assert legacy.rich_escape('[tool.advanced-alchemy]') == r'\\[tool.advanced-alchemy]'\n"
        "for mod in ('click', 'rich', 'rich_click'):\n"
        "    assert mod not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=_subprocess_env(),
        check=False,
    )
    assert result.returncode == 0, f"stderr={result.stderr}\nstdout={result.stdout}"


@pytest.mark.parametrize(
    ("cli_name", "alembic_fn_name", "excluded"),
    [
        ("show-current-revision", "current", set()),
        ("downgrade", "downgrade", set()),
        ("upgrade", "upgrade", set()),
        ("stamp", "stamp", set()),
        ("check", "check", set()),
        ("edit", "edit", set()),
        ("ensure-version", "ensure_version", set()),
        ("heads", "heads", set()),
        ("history", "history", set()),
        ("merge", "merge", set()),
        ("show", "show", set()),
        ("branches", "branches", set()),
        ("list-templates", "list_templates", set()),
        ("init", "init", {"template"}),
        ("make-migrations", "revision", {"process_revision_directives"}),
    ],
)
def test_alembic_cli_surface_parity_and_no_short_flag_collisions(
    cli_name: str,
    alembic_fn_name: str,
    excluded: set[str],
) -> None:
    """Every non-excluded Alembic CommandLine._KWARGS_OPTS parameter is derived without colliding with -c."""
    import inspect

    from alembic.config import CommandLine

    from alembic import command as alembic_command

    cli_group = add_migration_commands()
    cmd = cli_group.commands[cli_name]
    sig_params = inspect.signature(getattr(alembic_command, alembic_fn_name)).parameters
    expected_params = {
        name for name in sig_params if name != "config" and name not in excluded and name in CommandLine._KWARGS_OPTS
    }
    actual_params = {param.name for param in cmd.params if isinstance(param, click.Option)}
    assert expected_params <= actual_params

    short_c_owners = [param.name for param in cmd.params if "-c" in getattr(param, "opts", ())]
    assert short_c_owners == ["config"]


@pytest.mark.parametrize(
    ("cli_args", "method_name", "expected_kwargs"),
    [
        (
            ["--config", "tests.unit.fixtures.configs", "show-current-revision", "--check-heads"],
            "current",
            {"verbose": False, "check_heads": True},
        ),
        (
            ["--config", "tests.unit.fixtures.configs", "merge", "--no-prompt", "-m", "m1", "--splice", "heads"],
            "merge",
            {"revisions": "heads", "message": "m1", "branch_label": None, "rev_id": None, "splice": True},
        ),
    ],
)
def test_alembic_derived_options_forwarded_when_set(
    cli_runner: CliRunner,
    database_cli: Group,
    cli_args: list[str],
    method_name: str,
    expected_kwargs: dict[str, Any],
) -> None:
    """Newly derived Alembic options are forwarded to AlembicCommands only when set."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(database_cli, cli_args)
    assert result.exit_code == 0, result.output
    getattr(mock_alembic.return_value, method_name).assert_called_once_with(**expected_kwargs)


def test_make_migrations_forwards_depends_on_multiple(
    cli_runner: CliRunner,
    database_cli: Group,
) -> None:
    """make-migrations forwards repeated --depends-on values as a tuple to AlembicCommands.revision."""
    with patch("advanced_alchemy.alembic.commands.AlembicCommands") as mock_alembic:
        result = cli_runner.invoke(
            database_cli,
            [
                "--config",
                "tests.unit.fixtures.configs",
                "make-migrations",
                "--no-prompt",
                "-m",
                "dep rev",
                "--depends-on",
                "rev1",
                "--depends-on",
                "rev2",
            ],
        )
    assert result.exit_code == 0, result.output
    call_kwargs = mock_alembic.return_value.revision.call_args.kwargs
    assert call_kwargs["depends_on"] == ("rev1", "rev2")


def test_future_alembic_option_derived_and_forwarded(
    cli_runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A newly added Alembic CommandLine._KWARGS_OPTS option is derived and forwarded end-to-end."""
    from alembic.config import CommandLine

    from alembic import command as alembic_command

    seen: dict[str, Any] = {}

    def _fake_check(config: Any, dry_run: bool = False) -> None:
        seen["dry_run"] = dry_run

    patched_opts = dict(CommandLine._KWARGS_OPTS)
    patched_opts["dry_run"] = ("--dry-run", {"action": "store_true", "help": "Simulate check."})
    monkeypatch.setattr(CommandLine, "_KWARGS_OPTS", patched_opts)
    monkeypatch.setattr(alembic_command, "check", _fake_check)

    cli_group = add_migration_commands()
    assert "dry_run" in {param.name for param in cli_group.commands["check"].params}
    result = cli_runner.invoke(cli_group, ["--config", "tests.unit.fixtures.configs", "check", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert seen == {"dry_run": True}


def test_alembic_commands_rejects_unsupported_non_default_kwarg(monkeypatch: pytest.MonkeyPatch) -> None:
    """AlembicCommands raises ImproperConfigurationError when an unsupported option is explicitly passed."""
    from advanced_alchemy.alembic import commands as alembic_commands_mod
    from advanced_alchemy.config import SQLAlchemySyncConfig

    def _legacy_current(config: Any, verbose: bool = False) -> None:
        return None

    monkeypatch.setattr(alembic_commands_mod.migration_command, "current", _legacy_current)
    commands = alembic_commands_mod.AlembicCommands(SQLAlchemySyncConfig(connection_string="sqlite:///:memory:"))
    commands.current(verbose=False)
    with pytest.raises(ImproperConfigurationError, match="check_heads"):
        commands.current(check_heads=True)


def test_alembic_drop_all_and_dump_tables_work_without_rich(tmp_path: Path) -> None:
    """drop_all and dump_tables run cleanly when rich and rich_click are unavailable."""
    script = (
        "import asyncio, builtins, pathlib, sys\n"
        "blocked = {'rich', 'rich_click'}\n"
        "real_import = builtins.__import__\n"
        "def guarded_import(name, *args, **kwargs):\n"
        "    if name.split('.', 1)[0] in blocked:\n"
        "        raise ModuleNotFoundError(f'No module named {name!r}')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded_import\n"
        "from sqlalchemy import String, create_engine\n"
        "from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column\n"
        "from advanced_alchemy.alembic.utils import drop_all, dump_tables\n"
        "class Base(DeclarativeBase):\n"
        "    pass\n"
        "class Widget(Base):\n"
        "    __tablename__ = 'widget_no_rich'\n"
        "    id: Mapped[int] = mapped_column(primary_key=True)\n"
        "    name: Mapped[str] = mapped_column(String(50))\n"
        f"engine = create_engine('sqlite:///{tmp_path / 'no_rich.db'}')\n"
        "Base.metadata.create_all(engine)\n"
        "with Session(engine) as s:\n"
        "    s.add(Widget(id=1, name='sprocket'))\n"
        "    s.commit()\n"
        f"out_dir = pathlib.Path({str(tmp_path)!r}) / 'fixtures'\n"
        "asyncio.run(dump_tables(out_dir, Session(engine), [Widget]))\n"
        "assert (out_dir / 'widget_no_rich.json').exists()\n"
        "asyncio.run(drop_all(engine, 'alembic_version', Base.metadata))\n"
        "assert 'rich' not in sys.modules\n"
        "assert 'rich_click' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=_subprocess_env(),
        check=False,
    )
    assert result.returncode == 0, f"stderr={result.stderr}\nstdout={result.stdout}"

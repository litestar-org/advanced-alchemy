import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner
from sqlalchemy import String, select
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from advanced_alchemy.cli import add_migration_commands
from advanced_alchemy.config import SQLAlchemyAsyncConfig, SQLAlchemySyncConfig


def test_shell_command_registered_on_cli_and_litestar_group() -> None:
    """Verify the shell command is registered on both standalone and Litestar CLI groups."""
    from advanced_alchemy.extensions.litestar.cli import database_group

    alchemy_cli = add_migration_commands()
    assert "shell" in alchemy_cli.commands
    assert "shell" in database_group.commands


def test_shell_sync_config_discovers_models_and_runs_plain_repl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify shell discovers models and populates sync config helpers with --plain."""
    monkeypatch.syspath_prepend(str(tmp_path))
    module_file = tmp_path / "sync_shell_app.py"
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

    class FakeConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            captured["locals"] = locals

        def interact(self, banner: str = "") -> None:
            captured["banner"] = banner

    cli = add_migration_commands()
    runner = CliRunner()
    try:
        with patch("code.InteractiveConsole", FakeConsole):
            result = runner.invoke(cli, ["--config", "sync_shell_app:alchemy_config", "shell", "--plain"])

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
        sys.modules.pop("sync_shell_app", None)


def test_shell_async_config_discovers_models_and_selects_bind_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify shell works with SQLAlchemyAsyncConfig and --bind-key selection."""
    monkeypatch.syspath_prepend(str(tmp_path))
    module_file = tmp_path / "async_shell_app.py"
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

    class FakeConsole:
        def __init__(self, locals: dict[str, Any]) -> None:
            captured["locals"] = locals

        def interact(self, banner: str = "") -> None:
            captured["banner"] = banner

    cli = add_migration_commands()
    runner = CliRunner()
    try:
        with patch("code.InteractiveConsole", FakeConsole):
            result = runner.invoke(
                cli,
                ["--config", "async_shell_app:configs", "shell", "--bind-key", "analytics", "--plain"],
            )

        assert result.exit_code == 0, result.output
        ns = captured["locals"]
        assert isinstance(ns["config"], SQLAlchemyAsyncConfig)
        assert ns["config"].bind_key == "analytics"
        assert isinstance(ns["engine"], AsyncEngine)
        assert "AsyncOrder" in ns
        assert "bind: analytics" in captured["banner"]
    finally:
        sys.modules.pop("async_shell_app", None)


def test_shell_uses_ipython_when_available_and_plain_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify IPython is used when installed unless --plain is specified."""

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
    runner = CliRunner()

    result = runner.invoke(cli, ["shell"], obj={"configs": [config]})
    assert result.exit_code == 0, result.output
    start_ipython_mock.assert_called_once()
    call_kwargs = start_ipython_mock.call_args.kwargs
    assert call_kwargs["argv"] == []
    assert call_kwargs["user_ns"]["LocalItem"] is LocalItem
    assert call_kwargs["user_ns"]["select"] is select

    start_ipython_mock.reset_mock()
    plain_console = MagicMock()
    with patch("code.InteractiveConsole", return_value=plain_console) as console_cls:
        result_plain = runner.invoke(cli, ["shell", "--plain"], obj={"configs": [config]})

    assert result_plain.exit_code == 0, result_plain.output
    start_ipython_mock.assert_not_called()
    console_cls.assert_called_once()
    plain_console.interact.assert_called_once()


def test_shell_falls_back_to_interactive_console_when_ipython_missing() -> None:
    """Verify shell falls back cleanly to code.InteractiveConsole if IPython is not installed."""
    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:")
    cli = add_migration_commands()
    runner = CliRunner()
    fake_console = MagicMock()

    def _raise_missing_ipython(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "IPython":
            msg = "No module named 'IPython'"
            raise ImportError(msg)
        return __import__(name, *args, **kwargs)

    with (
        patch("advanced_alchemy.cli.import_module", side_effect=_raise_missing_ipython),
        patch("code.InteractiveConsole", return_value=fake_console) as console_cls,
    ):
        result = runner.invoke(cli, ["shell"], obj={"configs": [config]})

    assert result.exit_code == 0, result.output
    console_cls.assert_called_once()
    fake_console.interact.assert_called_once()

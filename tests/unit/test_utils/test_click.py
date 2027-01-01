import builtins
import importlib
import sys
import types
from typing import Optional

import click as base_click
import pytest


def _reload_utils_click(monkeypatch: "pytest.MonkeyPatch", variant: str) -> types.ModuleType:
    """Reload the compatibility module with a given rich-click variant.

    variant:
        - "none": simulate no rich-click installed
        - "old": rich-click without aliases support
        - "new": rich-click with aliases support
    """

    monkeypatch.syspath_prepend("")  # ensure reload works with patched imports

    for mod in ("advanced_alchemy.utils.cli_tools", "rich_click"):
        sys.modules.pop(mod, None)

    if variant == "none":
        real_import = builtins.__import__

        def blocking_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "rich_click":
                raise ImportError("rich_click not available")
            return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(builtins, "__import__", blocking_import)

    else:
        # Build a lightweight fake rich_click module that exposes all base click attributes
        class RichGroupBase(base_click.Group):
            pass

        if variant == "new":

            def _rich_group_init(self, *args, aliases=None, **kwargs) -> None:  # type: ignore[no-untyped-def]
                self.aliases = tuple(aliases or ())
                RichGroupBase.__init__(self, *args, **kwargs)

        else:

            def _rich_group_init(self, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
                RichGroupBase.__init__(self, *args, **kwargs)

        FakeRichGroup = type("FakeRichGroup", (RichGroupBase,), {"__init__": _rich_group_init})

        # Create a module-like object that also inherits base_click's attributes
        class FakeRichClickModule(types.ModuleType):
            """Fake rich_click module for testing."""

            RichGroup = FakeRichGroup

            def __getattr__(self, name: str) -> object:
                # Delegate to base click for any attribute not defined here
                return getattr(base_click, name)

        fake_rich_click = FakeRichClickModule("rich_click")

        monkeypatch.setitem(sys.modules, "rich_click", fake_rich_click)

    return importlib.import_module("advanced_alchemy.utils.cli_tools")


def _build_alias_group(mod: types.ModuleType, aliases: "tuple[str, ...]" = ("db",)) -> base_click.Group:
    @mod.group(name="database", aliases=aliases)
    def database_group() -> None: ...

    @mod.command(name="status", aliases=("st",))
    def status_cmd() -> None: ...

    database_group.add_command(status_cmd)
    return database_group  # type: ignore[return-value,no-any-return]


def test_plain_click_alias_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _reload_utils_click(monkeypatch, "none")

    group = _build_alias_group(mod)

    ctx = base_click.Context(group)
    cmd = group.get_command(ctx, "st")

    assert isinstance(group, mod.AliasedGroup)
    assert cmd is group.get_command(ctx, "status")


def test_plain_click_resolve_command_returns_canonical(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _reload_utils_click(monkeypatch, "none")
    group = _build_alias_group(mod)
    ctx = base_click.Context(group)

    cmd_name, cmd, remaining = group.resolve_command(ctx, ["st"])  # type: ignore[arg-type]
    assert cmd_name == "status"
    assert cmd is not None
    assert remaining == []


def test_old_rich_click_uses_aliased_group(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _reload_utils_click(monkeypatch, "old")
    group = _build_alias_group(mod)
    assert not mod._RICH_CLICK_ALIASES_SUPPORTED
    assert isinstance(group, mod.AliasedGroup)


def test_new_rich_click_prefers_rich_group(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _reload_utils_click(monkeypatch, "new")

    @mod.group(name="database", aliases=("db",))
    def grp() -> None: ...

    assert mod._RICH_CLICK_AVAILABLE
    assert mod._RICH_CLICK_ALIASES_SUPPORTED
    assert grp.__class__.__name__.startswith("FakeRichGroup")


def test_command_wrapper_stores_aliases_on_plain_click(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _reload_utils_click(monkeypatch, "none")

    @mod.command(name="ping", aliases=("p",))
    def ping() -> None: ...

    assert getattr(ping, "aliases", ()) == ("p",)


def test_importing_cli_tools_does_not_patch_click_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """Importing cli_tools leaves global click.Group.add_command and get_command untouched."""
    original_add = base_click.Group.add_command
    original_get = base_click.Group.get_command

    _reload_utils_click(monkeypatch, "none")

    assert base_click.Group.add_command is original_add
    assert base_click.Group.get_command is original_get
    assert not hasattr(base_click.Group, "_aa_alias_patched")


def test_parent_group_resolves_child_aliases_plain_click(monkeypatch: pytest.MonkeyPatch) -> None:
    """add_command_with_aliases registers hidden aliases on plain click parent groups."""
    mod = _reload_utils_click(monkeypatch, "none")

    @base_click.group(name="main")
    def parent_group() -> None:
        pass

    @mod.group(name="database", aliases=("db",))
    def child_group() -> None:
        pass

    mod.add_command_with_aliases(parent_group, child_group)

    ctx = base_click.Context(parent_group)
    by_name = parent_group.get_command(ctx, "database")
    resolved = parent_group.get_command(ctx, "db")

    assert by_name is not None
    assert not by_name.hidden
    assert resolved is not None
    assert resolved.name == "database"
    assert resolved.hidden is True


def test_parent_group_resolves_child_aliases_old_rich_click(monkeypatch: pytest.MonkeyPatch) -> None:
    """add_command_with_aliases registers hidden aliases with old rich-click (< 1.9.0)."""
    mod = _reload_utils_click(monkeypatch, "old")

    @base_click.group(name="main")
    def parent_group() -> None:
        pass

    @mod.group(name="database", aliases=("db",))
    def child_group() -> None:
        pass

    mod.add_command_with_aliases(parent_group, child_group)

    ctx = base_click.Context(parent_group)
    resolved = parent_group.get_command(ctx, "db")

    assert resolved is not None
    assert resolved.name == "database"
    assert resolved.hidden is True


def test_add_command_with_aliases_does_not_double_wrap_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Alias copies are created before add_command so non-idempotent wrappers wrap once per command."""
    mod = _reload_utils_click(monkeypatch, "none")
    wrap_counts: dict[str, int] = {}

    class WrappingGroup(base_click.Group):
        def add_command(self, cmd: base_click.Command, name: Optional[str] = None) -> None:
            if cmd.callback is not None:
                original = cmd.callback
                key = name or cmd.name or ""
                wrap_counts[key] = getattr(original, "_wrap_depth", 0) + 1

                def wrapped(*args: object, **kwargs: object) -> object:
                    return original(*args, **kwargs)

                wrapped._wrap_depth = wrap_counts[key]  # type: ignore[attr-defined]
                cmd.callback = wrapped
            super().add_command(cmd, name=name)

    @base_click.group(cls=WrappingGroup, name="main")
    def parent_group() -> None:
        pass

    @mod.group(name="database", aliases=("db",))
    def child_group() -> None:
        pass

    mod.add_command_with_aliases(parent_group, child_group)

    assert wrap_counts == {"database": 1, "db": 1}


def test_alias_collision_last_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """When two commands register the same alias, last registration wins."""
    mod = _reload_utils_click(monkeypatch, "none")

    @mod.group(name="main")
    def main_group() -> None:
        pass

    @mod.command(name="command-one", aliases=("c",))
    def cmd_one() -> None:
        pass

    @mod.command(name="command-two", aliases=("c",))
    def cmd_two() -> None:
        pass

    main_group.add_command(cmd_one)
    main_group.add_command(cmd_two)

    ctx = base_click.Context(main_group)
    resolved = main_group.get_command(ctx, "c")

    # Last registered command with alias "c" wins
    assert resolved is not None
    assert resolved.name == "command-two"


def test_non_aliased_command_lookup_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure patching doesn't break normal command lookup without aliases."""
    mod = _reload_utils_click(monkeypatch, "none")

    @mod.group(name="main")
    def main_group() -> None:
        pass

    @mod.command(name="simple")
    def simple_cmd() -> None:
        pass

    @mod.command(name="another", aliases=("a",))
    def another_cmd() -> None:
        pass

    main_group.add_command(simple_cmd)
    main_group.add_command(another_cmd)

    ctx = base_click.Context(main_group)

    # Non-aliased command should resolve by name
    simple_resolved = main_group.get_command(ctx, "simple")
    assert simple_resolved is not None
    assert simple_resolved.name == "simple"

    # Aliased command should resolve by both name and alias
    another_by_name = main_group.get_command(ctx, "another")
    another_by_alias = main_group.get_command(ctx, "a")
    assert another_by_name is not None
    assert another_by_alias is not None
    assert another_by_name.name == "another"
    assert another_by_alias.name == "another"


def test_new_rich_click_child_with_plain_click_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    """New rich-click child group added to plain click parent group via add_command_with_aliases."""
    mod = _reload_utils_click(monkeypatch, "new")

    @base_click.group(name="main")
    def parent_group() -> None:
        pass

    @mod.group(name="database", aliases=("db",))
    def child_group() -> None:
        pass

    mod.add_command_with_aliases(parent_group, child_group)

    ctx = base_click.Context(parent_group)
    by_name = parent_group.get_command(ctx, "database")
    by_alias = parent_group.get_command(ctx, "db")

    assert by_name is not None
    assert by_name.name == "database"
    assert by_alias is not None
    assert by_alias.name == "database"
    assert by_alias.hidden is True


def test_command_name_not_added_to_own_alias_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    """A command's own name is not added to the alias mapping.

    This ensures that looking up a command by its canonical name works
    through normal click resolution, not through alias mapping.
    """
    mod = _reload_utils_click(monkeypatch, "none")

    @mod.group(name="main")
    def main_group() -> None:
        pass

    @mod.command(name="status", aliases=("st", "stat"))
    def status_cmd() -> None:
        pass

    main_group.add_command(status_cmd)

    ctx = base_click.Context(main_group)

    # Command resolves by canonical name (through normal click)
    by_name = main_group.get_command(ctx, "status")
    # And by aliases (through alias mapping)
    by_alias_st = main_group.get_command(ctx, "st")
    by_alias_stat = main_group.get_command(ctx, "stat")

    assert by_name is not None
    assert by_alias_st is not None
    assert by_alias_stat is not None
    assert by_name.name == "status"
    assert by_alias_st.name == "status"
    assert by_alias_stat.name == "status"

    # The alias mapping should NOT contain the command's own name
    # This is why we do `self._alias_mapping.pop(command_name, None)`
    alias_mapping = getattr(main_group, "_alias_mapping", {})
    assert "status" not in alias_mapping
    assert "st" in alias_mapping
    assert "stat" in alias_mapping


def test_missing_click_and_rich_click_raises_missing_dependency_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reloading cli_tools without rich_click or click raises MissingDependencyError."""
    from advanced_alchemy.exceptions import MissingDependencyError

    monkeypatch.delitem(sys.modules, "advanced_alchemy.utils.cli_tools", raising=False)
    monkeypatch.delitem(sys.modules, "rich_click", raising=False)
    monkeypatch.delitem(sys.modules, "click", raising=False)
    real_import = builtins.__import__

    def blocking_import(name: str, *args: object, **kwargs: object) -> object:
        if name.split(".", 1)[0] in {"rich_click", "click"}:
            raise ImportError(f"{name} not available")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", blocking_import)

    with pytest.raises(MissingDependencyError) as exc_info:
        importlib.import_module("advanced_alchemy.utils.cli_tools")

    message = str(exc_info.value)
    assert "Package 'click'" in message
    assert "pip install advanced-alchemy[cli]" in message
    assert "pip install click" in message

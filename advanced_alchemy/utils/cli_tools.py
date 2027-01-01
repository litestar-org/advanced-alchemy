"""Compatibility utilities for Click and Rich-Click.

This module provides a small compatibility layer so CLI code can opt into
alias support without depending on Rich-Click 1.9+ being installed. When
Rich-Click with alias support is available it is used; otherwise a local
``AliasedGroup`` implementation mimics the behaviour for plain Click (or
older Rich-Click versions).

Usage:
    from advanced_alchemy.utils.cli_tools import click, group, command

    @group(name="database", aliases=["db"])
    def database_group():
        ...
"""

import copy
import inspect
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Final, Optional, TypeVar, Union, cast

from typing_extensions import ParamSpec

from advanced_alchemy.typing import rich_escape


def _supports_aliases_param(cls: type[Any]) -> bool:
    """Return True when ``cls`` or an ancestor ``__init__`` accepts ``aliases``."""
    for base in cls.__mro__:
        if base is object:
            continue
        init_fn = base.__dict__.get("__init__")
        if init_fn is None:
            continue
        try:
            if "aliases" in inspect.signature(init_fn).parameters:
                return True
        except (TypeError, ValueError):
            continue
    return False


_rich_click_available = False
_rich_click_aliases_supported = False
_rich_group_cls: "Optional[type[click.Group]]" = None
_rich_command_cls: "Optional[type[click.Command]]" = None

try:
    import rich_click as click
    from rich_click import RichGroup

    _rich_click_available = True
    _rich_click_aliases_supported = _supports_aliases_param(RichGroup)
    _rich_group_cls = RichGroup
    _rich_command_cls = cast("Optional[type[click.Command]]", getattr(click, "RichCommand", None))
except ImportError:
    try:
        import click  # type: ignore[no-redef]
    except ImportError as exc:
        from advanced_alchemy.exceptions import MissingDependencyError

        raise MissingDependencyError(package="click", install_package="cli") from exc

_RICH_CLICK_AVAILABLE: Final[bool] = _rich_click_available
_RICH_CLICK_ALIASES_SUPPORTED: Final[bool] = _rich_click_aliases_supported

if TYPE_CHECKING:
    _LiteralHelpCommandBase = click.Command
else:
    _LiteralHelpCommandBase = _rich_command_cls if _rich_command_cls is not None else click.Command

__all__ = [
    "BYTE_SIZE",
    "AliasedGroup",
    "LiteralHelpCommand",
    "add_command_with_aliases",
    "argument",
    "click",
    "command",
    "group",
    "option",
]

P = ParamSpec("P")
FC = TypeVar("FC", bound="Union[click.Command, Callable[..., Any]]")


class LiteralHelpCommand(_LiteralHelpCommandBase):
    """Click command that renders literal square brackets even under Rich markup."""

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        """Escape ``self.help`` only when Rich-Click renders help with ``text_markup='rich'``."""
        config = getattr(formatter, "config", None)
        if self.help and getattr(config, "text_markup", None) == "rich":
            original_help = self.help
            self.help = rich_escape(original_help)
            try:
                super().format_help(ctx, formatter)
            finally:
                self.help = original_help
            return
        super().format_help(ctx, formatter)


class AliasedGroup(click.Group):
    """Click group that understands command aliases.

    The implementation mirrors Rich-Click's alias handling so that plain
    Click environments can keep working when ``aliases`` are supplied.
    """

    def __init__(
        self,
        *args: Any,
        aliases: Optional[Iterable[str]] = None,
        **kwargs: Any,
    ) -> None:
        aliases_iterable = aliases or ()
        super().__init__(*args, **kwargs)
        self.aliases = tuple(aliases_iterable)
        self._alias_mapping: dict[str, str] = {}

    def add_command(
        self,
        cmd: click.Command,
        name: Optional[str] = None,
        aliases: Optional[Iterable[str]] = None,
        **kwargs: Any,
    ) -> None:
        super().add_command(cmd, name, **kwargs)
        command_name = name or cmd.name
        if command_name is None:
            return

        all_aliases: tuple[str, ...] = tuple(aliases or ()) + tuple(getattr(cmd, "aliases", ()) or ())
        for alias in all_aliases:
            self._alias_mapping[alias] = command_name
        self._alias_mapping.pop(command_name, None)

    def get_command(self, ctx: click.Context, cmd_name: str) -> Optional[click.Command]:
        resolved_name = self._alias_mapping.get(cmd_name, cmd_name)
        return super().get_command(ctx, resolved_name)

    def resolve_command(
        self, ctx: click.Context, args: list[str]
    ) -> tuple[Optional[str], Optional[click.Command], list[str]]:
        cmd_name, cmd, remaining_args = super().resolve_command(ctx, args)
        if cmd is None:
            return cmd_name, cmd, remaining_args
        canonical_name = cmd.name or cmd_name
        return canonical_name, cmd, remaining_args


class _ByteSizeParamType(click.ParamType):  # pyright: ignore[reportMissingTypeArgument]
    """Click parameter type for byte sizes such as ``1048576``, ``512K``, ``50M``, or ``2GiB``.

    The number is a whole number of bytes, optionally followed by ``K``, ``M``, or ``G``
    (1024-based) and an optional ``B`` or ``iB``, or by a bare ``B``. Matching is
    case-insensitive and surrounding whitespace is ignored.
    """

    __slots__ = ()

    name = "size"
    _pattern: "ClassVar[re.Pattern[str]]" = re.compile(
        r"(?P<number>\d+)(?:(?P<unit>[kmg])(?:i?b)?|b)?",
        re.IGNORECASE,
    )
    _multipliers: "ClassVar[dict[str, int]]" = {"k": 1024, "m": 1024**2, "g": 1024**3}

    def convert(self, value: Any, param: "Optional[click.Parameter]", ctx: "Optional[click.Context]") -> int:
        """Return the size in bytes.

        Args:
            value: Raw CLI option value.
            param: Click parameter associated with the option, if any.
            ctx: Active Click context, if any.

        Returns:
            Parsed positive integer byte count.

        Raises:
            click.BadParameter: If ``value`` does not match the size grammar or is below 1 byte.
        """
        size = self._parse_bytes(value)
        if size is None:
            msg = (
                f"{value!r} is not a valid size; use a whole number of bytes with an optional "
                "K, M, or G suffix, for example 1048576, 512K, 50M, or 2GiB."
            )
            return self.fail(msg, param, ctx)
        if size < 1:
            msg = f"{value!r} is not a valid size; the size must be at least 1 byte."
            return self.fail(msg, param, ctx)
        return size

    def _parse_bytes(self, value: Any) -> Optional[int]:
        """Parse an integer or byte-size string, returning ``None`` on invalid syntax."""
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        match = self._pattern.fullmatch(str(value).strip())
        if match is None:
            return None
        unit = match.group("unit")
        multiplier = self._multipliers[unit.lower()] if unit else 1
        return int(match.group("number")) * multiplier


BYTE_SIZE: Final[_ByteSizeParamType] = _ByteSizeParamType()


def _group_add_command_accepts_aliases(parent: click.Group) -> bool:
    """Return True when ``parent.add_command`` explicitly accepts an ``aliases`` parameter."""
    try:
        return "aliases" in inspect.signature(parent.add_command).parameters
    except (TypeError, ValueError):
        return False


def add_command_with_aliases(
    parent: click.Group,
    cmd: click.Command,
    name: Optional[str] = None,
) -> None:
    """Register ``cmd`` and its aliases on ``parent`` without patching Click globally.

    Uses native ``parent.add_command(..., aliases=...)`` when ``parent.add_command``
    accepts ``aliases``. Otherwise copies ``cmd`` with ``hidden=True`` for each
    distinct alias before calling ``parent.add_command(cmd, name=name)`` so
    non-idempotent command wrappers such as ``LitestarGroup.add_command`` do not
    wrap ``cmd.callback`` twice, then registers each hidden alias command.

    Args:
        parent: Parent Click group receiving the command.
        cmd: Command or subgroup to register.
        name: Optional canonical command name override.
    """
    canonical_name = name or cmd.name
    raw_aliases: tuple[str, ...] = tuple(getattr(cmd, "aliases", ()) or ())
    distinct_aliases = tuple(alias for alias in raw_aliases if alias and alias != canonical_name)

    if distinct_aliases and _group_add_command_accepts_aliases(parent):
        cast("Any", parent.add_command)(cmd, name=name, aliases=distinct_aliases)
        return

    alias_commands: list[tuple[str, click.Command]] = []
    for alias in distinct_aliases:
        alias_cmd = copy.copy(cmd)
        alias_cmd.hidden = True
        alias_commands.append((alias, alias_cmd))

    parent.add_command(cmd, name=name)
    for alias, alias_cmd in alias_commands:
        parent.add_command(alias_cmd, name=alias)


def _alias_enabled_group_class(cls: Optional[type[click.Group]], aliases: Optional[Iterable[str]]) -> type[click.Group]:
    """Choose a group class that can accept ``aliases`` safely."""

    base_cls: type[click.Group]
    if cls is not None:
        base_cls = cls
    elif _RICH_CLICK_ALIASES_SUPPORTED and _rich_group_cls is not None:
        base_cls = _rich_group_cls
    else:
        base_cls = AliasedGroup

    if aliases is None or _supports_aliases_param(base_cls):
        return base_cls

    class AliasedCustomGroup(AliasedGroup, base_cls):  # type: ignore[valid-type,misc]
        """Hybrid group that adds alias handling to a custom group class."""

    AliasedCustomGroup.__name__ = f"Aliased{base_cls.__name__}"
    return AliasedCustomGroup


def group(
    name: Optional[str] = None,
    cls: Optional[type[click.Group]] = None,
    **attrs: Any,
) -> Callable[[Callable[P, Any]], click.Group]:
    """Wrapper around ``click.group`` with alias support."""

    aliases = attrs.get("aliases")
    group_cls = _alias_enabled_group_class(cls, aliases)
    return click.group(name=name, cls=group_cls, **attrs)


def command(
    name: Optional[str] = None,
    cls: Optional[type[click.Command]] = None,
    **attrs: Any,
) -> Callable[[Callable[P, Any]], click.Command]:
    """Wrapper around ``click.command`` that preserves aliases on plain Click."""

    target_cls = cls or click.Command
    aliases = attrs.pop("aliases", None)

    if aliases and not _supports_aliases_param(target_cls):

        def decorator(func: Callable[P, Any]) -> click.Command:
            cmd = click.command(name=name, cls=target_cls, **attrs)(func)
            cmd.aliases = tuple(aliases)  # type: ignore[attr-defined]
            return cmd

        return decorator

    return click.command(name=name, cls=target_cls, **attrs)


def argument(
    *param_decls: str,
    cls: "Optional[type[click.Argument]]" = None,
    **attrs: Any,
) -> "Callable[[FC], FC]":
    """Wrapper around ``click.argument`` preserving typed decorator signatures."""

    if cls is not None:
        attrs["cls"] = cls
    decorator: Any = click.argument(*param_decls, **attrs)  # pyright: ignore[reportUnknownMemberType]
    return cast("Callable[[FC], FC]", decorator)


def option(
    *param_decls: str,
    cls: "Optional[type[click.Option]]" = None,
    **attrs: Any,
) -> "Callable[[FC], FC]":
    """Wrapper around ``click.option`` preserving typed decorator signatures."""

    if cls is not None:
        attrs["cls"] = cls
    decorator: Any = click.option(*param_decls, **attrs)  # pyright: ignore[reportUnknownMemberType]
    return cast("Callable[[FC], FC]", decorator)

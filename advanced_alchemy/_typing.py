"""Lazy compatibility forwarding module for :mod:`advanced_alchemy.typing`.

Retains historical imports from ``advanced_alchemy._typing`` during the 1.x
release line without eagerly importing optional dependencies.
"""

import enum
import threading
from typing import TYPE_CHECKING, Any, Final, Union

from typing_extensions import Literal

import advanced_alchemy.typing as aa_typing


def attrs_define_stub(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
    """Placeholder implementation for ``attrs.define``."""
    return lambda cls: cls  # pyright: ignore[reportUnknownVariableType,reportUnknownLambdaType]


def attrs_field_stub(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
    """Placeholder implementation for ``attrs.field``."""
    return None


if TYPE_CHECKING:
    try:
        from attrs import define as attrs_define
        from attrs import field as attrs_field
    except ImportError:
        attrs_define = attrs_define_stub
        attrs_field = attrs_field_stub

    from advanced_alchemy.typing import (
        _ATTRS_NOTHING_STUB as ATTRS_NOTHING_STUB,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _NODEFAULT_STUB as NODEFAULT_STUB,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _UNSET_STUB as UNSET_STUB,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        ARGON2_INSTALLED,
        ATTRS_INSTALLED,
        BCRYPT_INSTALLED,
        CATTRS_INSTALLED,
        CLICK_INSTALLED,
        CRYPTOGRAPHY_INSTALLED,
        LITESTAR_INSTALLED,
        MSGSPEC_INSTALLED,
        NODEFAULT,
        NUMPY_INSTALLED,
        ORJSON_INSTALLED,
        PASSLIB_INSTALLED,
        PWDLIB_INSTALLED,
        PYDANTIC_INSTALLED,
        PYDANTIC_MISSING,
        PYOTP_INSTALLED,
        RICH_CLICK_INSTALLED,
        RICH_INSTALLED,
        SQLMODEL_INSTALLED,
        UNSET,
        UUID_UTILS_INSTALLED,
        AttrsInstance,
        AttrsLike,
        BaseModel,
        BaseModelLike,
        CattrsStructureHandlerNotFoundError,
        ConfirmLike,
        ConsoleLike,
        DataclassProtocol,
        DecodeError,
        DictProtocol,
        DTOData,
        DTODataLike,
        FailFast,
        PromptLike,
        RichConfirm,
        RichConsole,
        RichPrompt,
        RichTable,
        SQLModelBase,
        SQLModelBaseLike,
        Struct,
        StructLike,
        T,
        T_co,
        TableLike,
        TypeAdapter,
        TypeAdapterProtocol,
        UnsetType,
        UUIDUtils,
        ValidationError,
        attrs_asdict,
        attrs_fields,
        attrs_has,
        attrs_nothing,
        cattrs_global_converter,
        cattrs_structure,
        cattrs_unstructure,
        convert,
        get_rich_console,
        is_struct,
        is_struct_type,
        msgspec_asdict,
        msgspec_fields,
        rich_escape,
    )
    from advanced_alchemy.typing import (
        _attrs_asdict_stub as attrs_asdict_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _attrs_fields_stub as attrs_fields_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _attrs_has_stub as attrs_has_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _AttrsNothingStub as AttrsNothingStub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _CattrsStructureHandlerNotFoundStubError as CattrsStructureHandlerNotFoundStubError,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _convert_stub as convert_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _DecodeStubError as DecodeStubError,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _FailFastStub as FailFastStub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _is_struct_stub as is_struct_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _is_struct_type_stub as is_struct_type_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _msgspec_asdict_stub as msgspec_asdict_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _msgspec_fields_stub as msgspec_fields_stub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _NoDefaultStubEnum as NoDefaultStubEnum,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _TypeAdapterStub as TypeAdapterStub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _UnsetTypeStub as UnsetTypeStub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _UUIDUtilsStub as UUIDUtilsStub,  # pyright: ignore[reportPrivateUsage]
    )
    from advanced_alchemy.typing import (
        _ValidationStubError as ValidationStubError,  # pyright: ignore[reportPrivateUsage]
    )


class EmptyEnum(enum.Enum):
    """A sentinel enum used as placeholder."""

    EMPTY = 0


Empty: Final = EmptyEnum.EMPTY

if TYPE_CHECKING:
    EmptyType = Union[Literal[EmptyEnum.EMPTY], UnsetType]


_EMPTY_TYPE_LOCK: Final[threading.Lock] = threading.Lock()

_ALIASES: "dict[str, str]" = {
    "ATTRS_NOTHING_STUB": "_ATTRS_NOTHING_STUB",
    "AttrsNothingStub": "_AttrsNothingStub",
    "CattrsStructureHandlerNotFoundStubError": "_CattrsStructureHandlerNotFoundStubError",
    "DecodeStubError": "_DecodeStubError",
    "DictProtocol": "_DictProtocol",
    "FailFastStub": "_FailFastStub",
    "NODEFAULT_STUB": "_NODEFAULT_STUB",
    "NoDefaultStubEnum": "_NoDefaultStubEnum",
    "TypeAdapterStub": "_TypeAdapterStub",
    "UNSET_STUB": "_UNSET_STUB",
    "UUIDUtilsStub": "_UUIDUtilsStub",
    "UnsetTypeStub": "_UnsetTypeStub",
    "ValidationStubError": "_ValidationStubError",
    "attrs_asdict_stub": "_attrs_asdict_stub",
    "attrs_fields_stub": "_attrs_fields_stub",
    "attrs_has_stub": "_attrs_has_stub",
    "convert_stub": "_convert_stub",
    "is_struct_stub": "_is_struct_stub",
    "is_struct_type_stub": "_is_struct_type_stub",
    "msgspec_asdict_stub": "_msgspec_asdict_stub",
    "msgspec_fields_stub": "_msgspec_fields_stub",
}


__all__ = (
    "ARGON2_INSTALLED",
    "ATTRS_INSTALLED",
    "ATTRS_NOTHING_STUB",
    "BCRYPT_INSTALLED",
    "CATTRS_INSTALLED",
    "CLICK_INSTALLED",
    "CRYPTOGRAPHY_INSTALLED",
    "LITESTAR_INSTALLED",
    "MSGSPEC_INSTALLED",
    "NODEFAULT",
    "NODEFAULT_STUB",
    "NUMPY_INSTALLED",
    "ORJSON_INSTALLED",
    "PASSLIB_INSTALLED",
    "PWDLIB_INSTALLED",
    "PYDANTIC_INSTALLED",
    "PYDANTIC_MISSING",
    "PYOTP_INSTALLED",
    "RICH_CLICK_INSTALLED",
    "RICH_INSTALLED",
    "SQLMODEL_INSTALLED",
    "UNSET",
    "UNSET_STUB",
    "UUID_UTILS_INSTALLED",
    "AttrsInstance",
    "AttrsLike",
    "AttrsNothingStub",
    "BaseModel",
    "BaseModelLike",
    "CattrsStructureHandlerNotFoundError",
    "CattrsStructureHandlerNotFoundStubError",
    "ConfirmLike",
    "ConsoleLike",
    "DTOData",
    "DTODataLike",
    "DataclassProtocol",
    "DecodeError",
    "DecodeStubError",
    "DictProtocol",
    "Empty",
    "EmptyEnum",
    "EmptyType",
    "FailFast",
    "FailFastStub",
    "NoDefaultStubEnum",
    "PromptLike",
    "RichConfirm",
    "RichConsole",
    "RichPrompt",
    "RichTable",
    "SQLModelBase",
    "SQLModelBaseLike",
    "Struct",
    "StructLike",
    "T",
    "T_co",
    "TableLike",
    "TypeAdapter",
    "TypeAdapterProtocol",
    "TypeAdapterStub",
    "UUIDUtils",
    "UUIDUtilsStub",
    "UnsetType",
    "UnsetTypeStub",
    "ValidationError",
    "ValidationStubError",
    "attrs_asdict",
    "attrs_asdict_stub",
    "attrs_define",
    "attrs_define_stub",
    "attrs_field",
    "attrs_field_stub",
    "attrs_fields",
    "attrs_fields_stub",
    "attrs_has",
    "attrs_has_stub",
    "attrs_nothing",
    "cattrs_global_converter",
    "cattrs_structure",
    "cattrs_unstructure",
    "convert",
    "convert_stub",
    "get_rich_console",
    "is_struct",
    "is_struct_stub",
    "is_struct_type",
    "is_struct_type_stub",
    "msgspec_asdict",
    "msgspec_asdict_stub",
    "msgspec_fields",
    "msgspec_fields_stub",
    "rich_escape",
)

_ALL_EXPORTS: Final[frozenset[str]] = frozenset(__all__)

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        if name not in _ALL_EXPORTS:
            msg = f"module {__name__!r} has no attribute {name!r}"
            raise AttributeError(msg)
        if name == "EmptyType":
            with _EMPTY_TYPE_LOCK:
                existing = globals().get(name)
                if existing is not None:
                    return existing
                value = Union[Literal[EmptyEnum.EMPTY], aa_typing.UnsetType]
                globals()[name] = value
                return value
        if name in {"attrs_define", "attrs_field"}:
            try:
                from attrs import define as _real_attrs_define
                from attrs import field as _real_attrs_field

                loaded: dict[str, Any] = {"attrs_define": _real_attrs_define, "attrs_field": _real_attrs_field}
            except ImportError:
                loaded = {"attrs_define": attrs_define_stub, "attrs_field": attrs_field_stub}
            globals().update(loaded)
            return loaded[name]
        target = _ALIASES.get(name, name)
        if hasattr(aa_typing, target):
            value = getattr(aa_typing, target)
            globals()[name] = value
            return value
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)


def __dir__() -> "list[str]":
    return sorted(set(globals()) | set(__all__))

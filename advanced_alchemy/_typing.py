# ruff: noqa: RUF100, PLR0913, A002, DOC201, PLR6301, PLR0917, ARG004, ARG002, ARG001
"""Foundational type shims for optional dependencies.

Provides feature-detection flags and stub types used across the package
when optional libraries (pydantic, msgspec, attrs, cattrs, litestar,
sqlmodel, numpy) are not installed.

This module is the single source of truth for ``*_INSTALLED`` flags and
optional-dependency placeholder types.  Public re-exports live in
:mod:`advanced_alchemy.typing`.
"""

import enum
from dataclasses import dataclass
from importlib.util import find_spec
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    ClassVar,
    Final,
    Generic,
    Optional,
    Protocol,
    Union,
    cast,
    runtime_checkable,
)

from typing_extensions import Literal, TypeGuard, TypeVar, dataclass_transform

if TYPE_CHECKING:
    from sqlalchemy.orm import Mapper
    from sqlalchemy.sql import FromClause


# ---------------------------------------------------------------------------
# Feature-detection flags (use ``find_spec`` to avoid eagerly importing).
# ---------------------------------------------------------------------------
ARGON2_INSTALLED = find_spec("argon2") is not None
ATTRS_INSTALLED = find_spec("attrs") is not None
BCRYPT_INSTALLED = find_spec("bcrypt") is not None
CATTRS_INSTALLED = find_spec("cattrs") is not None
CRYPTOGRAPHY_INSTALLED = find_spec("cryptography") is not None
LITESTAR_INSTALLED = find_spec("litestar") is not None
MSGSPEC_INSTALLED = find_spec("msgspec") is not None
NUMPY_INSTALLED = find_spec("numpy") is not None
ORJSON_INSTALLED = find_spec("orjson") is not None
PASSLIB_INSTALLED = find_spec("passlib") is not None
PWDLIB_INSTALLED = find_spec("pwdlib") is not None
PYDANTIC_INSTALLED = find_spec("pydantic") is not None
PYOTP_INSTALLED = find_spec("pyotp") is not None
SQLMODEL_INSTALLED = find_spec("sqlmodel") is not None
UUID_UTILS_INSTALLED = find_spec("uuid_utils") is not None


# ---------------------------------------------------------------------------
# Generic protocols and TypeVars.
# ---------------------------------------------------------------------------
T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)


@runtime_checkable
class DataclassProtocol(Protocol):
    """Protocol for instance checking dataclasses."""

    __dataclass_fields__: "ClassVar[dict[str, Any]]"


@runtime_checkable
class DictProtocol(Protocol):
    """Protocol for objects with a __dict__ attribute."""

    __dict__: dict[str, Any]


# ---------------------------------------------------------------------------
# SQLModel placeholder.
# ---------------------------------------------------------------------------
class SQLModelBaseLike:
    """Placeholder for sqlmodel.SQLModel when the package is not installed.

    Declares the same structural attributes as :class:`ModelProtocol`
    so that type checkers can see SQLModel ``table=True`` models as
    protocol-compatible without requiring the real SQLModel package.
    """

    if TYPE_CHECKING:
        __table__: "ClassVar[FromClause]"
        __mapper__: "ClassVar[Mapper[Any]]"

    model_fields: ClassVar[dict[str, Any]] = {}


if SQLMODEL_INSTALLED:
    from sqlmodel import SQLModel as SQLModelBase
else:
    SQLModelBase = SQLModelBaseLike  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# Pydantic shims.
# ---------------------------------------------------------------------------
class BaseModelLike:
    """Placeholder implementation."""

    model_fields: ClassVar[dict[str, Any]] = {}
    __slots__ = ("__dict__", "__pydantic_extra__", "__pydantic_fields_set__", "__pydantic_private__")

    def __init__(self, **data: Any) -> None:
        for key, value in data.items():
            setattr(self, key, value)

    def model_dump(  # noqa: PLR0913
        self,
        /,
        *,
        include: "Optional[Any]" = None,  # noqa: ARG002
        exclude: "Optional[Any]" = None,  # noqa: ARG002
        context: "Optional[Any]" = None,  # noqa: ARG002
        by_alias: bool = False,  # noqa: ARG002
        exclude_unset: bool = False,  # noqa: ARG002
        exclude_defaults: bool = False,  # noqa: ARG002
        exclude_none: bool = False,  # noqa: ARG002
        round_trip: bool = False,  # noqa: ARG002
        warnings: "Union[bool, Literal['none', 'warn', 'error']]" = True,  # noqa: ARG002
        serialize_as_any: bool = False,  # noqa: ARG002
    ) -> "dict[str, Any]":
        """Placeholder implementation."""
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}

    def model_dump_json(  # noqa: PLR0913
        self,
        /,
        *,
        include: "Optional[Any]" = None,  # noqa: ARG002
        exclude: "Optional[Any]" = None,  # noqa: ARG002
        context: "Optional[Any]" = None,  # noqa: ARG002
        by_alias: bool = False,  # noqa: ARG002
        exclude_unset: bool = False,  # noqa: ARG002
        exclude_defaults: bool = False,  # noqa: ARG002
        exclude_none: bool = False,  # noqa: ARG002
        round_trip: bool = False,  # noqa: ARG002
        warnings: "Union[bool, Literal['none', 'warn', 'error']]" = True,  # noqa: ARG002
        serialize_as_any: bool = False,  # noqa: ARG002
    ) -> str:
        """Placeholder implementation."""
        return "{}"


class TypeAdapterProtocol(Protocol[T_co]):
    """Structural protocol satisfied by Pydantic ``TypeAdapter`` and ``TypeAdapterStub``."""

    def validate_python(
        self,
        object: Any,
        /,
        *,
        strict: "Optional[bool]" = ...,
        from_attributes: "Optional[bool]" = ...,
        context: "Optional[dict[str, Any]]" = ...,
        experimental_allow_partial: "Union[bool, Literal['off', 'on', 'trailing-strings']]" = ...,
    ) -> T_co:
        """Validate a Python object against the adapted type."""
        ...


class TypeAdapterStub(Generic[T]):
    """Placeholder implementation."""

    def __init__(
        self,
        type: Any,  # noqa: A002
        *,
        config: "Optional[Any]" = None,  # noqa: ARG002
        _parent_depth: int = 2,  # noqa: ARG002
        module: "Optional[str]" = None,  # noqa: ARG002
    ) -> None:
        """Initialize."""
        self._type = type

    def validate_python(  # noqa: PLR0913
        self,
        object: Any,
        /,
        *,
        strict: "Optional[bool]" = None,  # noqa: ARG002
        from_attributes: "Optional[bool]" = None,  # noqa: ARG002
        context: "Optional[dict[str, Any]]" = None,  # noqa: ARG002
        experimental_allow_partial: "Union[bool, Literal['off', 'on', 'trailing-strings']]" = False,  # noqa: ARG002
    ) -> T:
        """Validate Python object."""
        return cast("T", object)


@dataclass
class FailFastStub:
    """Placeholder implementation for FailFast."""

    fail_fast: bool = True


try:
    from pydantic import BaseModel as _RealBaseModel
    from pydantic import FailFast as _RealFailFast
    from pydantic import TypeAdapter as _RealTypeAdapter

    BaseModel = _RealBaseModel
    TypeAdapter = _RealTypeAdapter
    FailFast = _RealFailFast
except ImportError:
    BaseModel = BaseModelLike  # type: ignore[assignment,misc]
    TypeAdapter = TypeAdapterStub  # type: ignore[assignment,misc]
    FailFast = FailFastStub  # type: ignore[assignment,misc]


def _resolve_pydantic_missing() -> Any:
    if not PYDANTIC_INSTALLED:
        return None
    try:
        from pydantic import MISSING
    except ImportError:
        pass
    else:
        return MISSING
    try:
        from pydantic.experimental.missing_sentinel import MISSING as EXPERIMENTAL_MISSING
    except ImportError:
        return None
    return EXPERIMENTAL_MISSING


PYDANTIC_MISSING: Final[Any] = _resolve_pydantic_missing()
"""Pydantic's ``MISSING`` sentinel, or ``None`` when the installed Pydantic does not provide one."""


# ---------------------------------------------------------------------------
# Msgspec shims.
# ---------------------------------------------------------------------------
@dataclass_transform()
class StructLike:
    """Placeholder implementation."""

    __struct_fields__: ClassVar[tuple[str, ...]] = ()
    __slots__ = ()

    def __init__(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)


class DecodeStubError(Exception):
    """Placeholder for ``msgspec.DecodeError``."""


class ValidationStubError(DecodeStubError):
    """Placeholder for ``msgspec.ValidationError``."""


class NoDefaultStubEnum(enum.Enum):
    NODEFAULT = "NODEFAULT"


NODEFAULT_STUB = NoDefaultStubEnum.NODEFAULT


def msgspec_fields_stub(type_or_instance: Any) -> "tuple[Any, ...]":
    """Placeholder for ``msgspec.structs.fields``."""
    return ()


def is_struct_stub(obj: Any) -> "TypeGuard[StructLike]":
    """Check whether ``obj`` is a ``Struct`` instance."""
    return isinstance(obj, StructLike)


def is_struct_type_stub(tp: Any) -> "TypeGuard[type[StructLike]]":
    """Check whether ``tp`` is a ``Struct`` subclass."""
    return isinstance(tp, type) and issubclass(tp, StructLike)


def convert_stub(  # noqa: PLR0913
    obj: Any,  # noqa: ARG001
    type: Any,  # noqa: A002,ARG001
    *,
    strict: bool = True,  # noqa: ARG001
    from_attributes: bool = False,  # noqa: ARG001
    dec_hook: "Optional[Any]" = None,  # noqa: ARG001
    builtin_types: "Optional[Any]" = None,  # noqa: ARG001
    str_keys: bool = False,  # noqa: ARG001
) -> Any:
    """Placeholder implementation."""
    return {}


def msgspec_asdict_stub(struct: Any) -> "dict[str, Any]":
    """Collect the set fields of a struct-like object without ``msgspec``."""
    return {name: getattr(struct, name) for name in struct.__struct_fields__ if hasattr(struct, name)}


class UnsetTypeStub(enum.Enum):
    UNSET = "UNSET"


UNSET_STUB = UnsetTypeStub.UNSET


if TYPE_CHECKING:
    try:
        from msgspec import NODEFAULT, UNSET, DecodeError, Struct, UnsetType, ValidationError, convert
        from msgspec.structs import asdict as msgspec_asdict
        from msgspec.structs import fields as msgspec_fields
    except ImportError:
        Struct = StructLike  # type: ignore[assignment,misc]
        DecodeError = DecodeStubError  # type: ignore[assignment,misc]
        ValidationError = ValidationStubError  # type: ignore[assignment,misc]
        NODEFAULT = NODEFAULT_STUB  # type: ignore[assignment,misc]  # pyright: ignore[reportConstantRedefinition]
        UnsetType = UnsetTypeStub  # type: ignore[assignment,misc]
        UNSET = UNSET_STUB  # type: ignore[assignment,misc]  # pyright: ignore[reportConstantRedefinition]
        convert = convert_stub
        msgspec_asdict = msgspec_asdict_stub
        msgspec_fields = msgspec_fields_stub

    try:
        from msgspec.inspect import is_struct, is_struct_type
    except ImportError:
        is_struct = is_struct_stub  # type: ignore[assignment]
        is_struct_type = is_struct_type_stub  # type: ignore[assignment]
else:
    try:
        from msgspec import NODEFAULT as _REAL_NODEFAULT
        from msgspec import UNSET as _REAL_UNSET
        from msgspec import DecodeError as _RealDecodeError
        from msgspec import Struct as _RealStruct
        from msgspec import UnsetType as _RealUnsetType
        from msgspec import ValidationError as _RealValidationError
        from msgspec import convert as _real_convert
        from msgspec.structs import asdict as _real_msgspec_asdict
        from msgspec.structs import fields as _real_msgspec_fields

        Struct = _RealStruct
        DecodeError = _RealDecodeError
        ValidationError = _RealValidationError
        NODEFAULT = _REAL_NODEFAULT
        UnsetType = _RealUnsetType
        UNSET = _REAL_UNSET
        convert = _real_convert
        msgspec_asdict = cast("Callable[[Any], dict[str, Any]]", _real_msgspec_asdict)
        msgspec_fields = cast("Callable[[Any], tuple[Any, ...]]", _real_msgspec_fields)
        try:
            from msgspec.inspect import is_struct as _real_is_struct
            from msgspec.inspect import is_struct_type as _real_is_struct_type

            is_struct = _real_is_struct
            is_struct_type = _real_is_struct_type
        except ImportError:

            def _fallback_is_struct(obj: Any) -> "TypeGuard[_RealStruct]":
                """Check whether ``obj`` is a ``msgspec.Struct`` instance."""
                return isinstance(obj, _RealStruct)

            def _fallback_is_struct_type(tp: Any) -> "TypeGuard[type[_RealStruct]]":
                """Check whether ``tp`` is a ``msgspec.Struct`` subclass."""
                return isinstance(tp, type) and issubclass(tp, _RealStruct)

            is_struct = _fallback_is_struct
            is_struct_type = _fallback_is_struct_type
    except ImportError:
        Struct = StructLike
        DecodeError = DecodeStubError
        ValidationError = ValidationStubError
        NODEFAULT = NODEFAULT_STUB
        UnsetType = UnsetTypeStub
        UNSET = UNSET_STUB
        convert = convert_stub
        msgspec_asdict = msgspec_asdict_stub
        msgspec_fields = msgspec_fields_stub
        is_struct = is_struct_stub
        is_struct_type = is_struct_type_stub


# ---------------------------------------------------------------------------
# Litestar DTO shims.
# ---------------------------------------------------------------------------
@runtime_checkable
class DTODataLike(Protocol[T]):
    """Placeholder implementation."""

    __slots__ = ("_backend", "_data_as_builtins")

    def __init__(self, backend: Any, data_as_builtins: Any) -> None:
        """Initialize."""

    def create_instance(self, **kwargs: Any) -> T:
        return cast("T", kwargs)

    def update_instance(self, instance: T, **kwargs: Any) -> T:
        """Update instance."""
        return cast("T", kwargs)

    def as_builtins(self) -> Any:
        """Convert to builtins."""
        return {}


try:
    from litestar.dto.data_structures import DTOData as _RealDTOData  # pyright: ignore[reportUnknownVariableType]

    DTOData = _RealDTOData
except ImportError:
    DTOData = DTODataLike  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# Attrs shims.
# ---------------------------------------------------------------------------
@dataclass_transform()
class AttrsLike:
    """Placeholder Implementation for attrs classes"""

    __attrs_attrs__: ClassVar[tuple[Any, ...]] = ()
    __slots__ = ()

    def __init__(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}()"


def attrs_asdict_stub(*args: Any, **kwargs: Any) -> "dict[str, Any]":  # noqa: ARG001
    """Placeholder implementation"""
    return {}


def attrs_define_stub(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
    """Placeholder implementation"""
    return lambda cls: cls  # pyright: ignore[reportUnknownVariableType,reportUnknownLambdaType]


def attrs_field_stub(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
    """Placeholder implementation"""
    return None


def attrs_fields_stub(*args: Any, **kwargs: Any) -> "tuple[Any, ...]":  # noqa: ARG001
    """Placeholder implementation"""
    return ()


def attrs_has_stub(*args: Any, **kwargs: Any) -> bool:  # noqa: ARG001
    """Placeholder implementation"""
    return False


class AttrsNothingStub:
    """Placeholder for attrs.NOTHING sentinel value"""

    def __repr__(self) -> str:
        return "NOTHING"


ATTRS_NOTHING_STUB = AttrsNothingStub()


try:
    from attrs import NOTHING as _real_attrs_nothing  # noqa: N811
    from attrs import AttrsInstance as _RealAttrsInstance  # pyright: ignore
    from attrs import asdict as _real_attrs_asdict
    from attrs import define as _real_attrs_define
    from attrs import field as _real_attrs_field
    from attrs import fields as _real_attrs_fields
    from attrs import has as _real_attrs_has

    AttrsInstance = _RealAttrsInstance
    attrs_asdict = _real_attrs_asdict
    attrs_define = _real_attrs_define
    attrs_field = _real_attrs_field
    attrs_fields = _real_attrs_fields
    attrs_has = _real_attrs_has
    attrs_nothing = _real_attrs_nothing
except ImportError:
    AttrsInstance = AttrsLike  # type: ignore[misc]
    attrs_asdict = attrs_asdict_stub
    attrs_define = attrs_define_stub
    attrs_field = attrs_field_stub
    attrs_fields = attrs_fields_stub
    attrs_has = attrs_has_stub  # type: ignore[assignment]
    attrs_nothing = ATTRS_NOTHING_STUB  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Cattrs shims.
# ---------------------------------------------------------------------------
class CattrsStructureHandlerNotFoundStubError(Exception):
    """Placeholder implementation."""


cattrs_global_converter: Any = None
"""The ``cattrs`` global converter, or ``None`` when ``cattrs`` is not installed."""
CattrsStructureHandlerNotFoundError: "type[Exception]" = CattrsStructureHandlerNotFoundStubError
try:
    from cattrs import global_converter as _real_cattrs_global_converter
    from cattrs.errors import StructureHandlerNotFoundError as _RealCattrsStructureHandlerNotFoundError

    cattrs_global_converter = _real_cattrs_global_converter
    CattrsStructureHandlerNotFoundError = _RealCattrsStructureHandlerNotFoundError
except ImportError:
    pass

try:
    from cattrs import structure as cattrs_structure
    from cattrs import unstructure as cattrs_unstructure
except ImportError:

    def cattrs_unstructure(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        """Placeholder implementation"""
        return {}

    def cattrs_structure(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        """Placeholder implementation"""
        return {}


class UUIDUtilsStub:
    """Placeholder implementation for ``uuid_utils.UUID``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


if TYPE_CHECKING:
    UUIDUtils = UUIDUtilsStub
else:
    try:
        import uuid_utils as _uuid_utils  # pyright: ignore[reportMissingImports]

        UUIDUtils = _uuid_utils.UUID  # pyright: ignore[reportUnknownMemberType]
    except ImportError:
        UUIDUtils = UUIDUtilsStub


# ---------------------------------------------------------------------------
# Generic sentinel for "no value supplied".
# ---------------------------------------------------------------------------
class EmptyEnum(enum.Enum):
    """A sentinel enum used as placeholder."""

    EMPTY = 0


EmptyType = Union[Literal[EmptyEnum.EMPTY], UnsetType]
Empty: Final = EmptyEnum.EMPTY


__all__ = (
    "ARGON2_INSTALLED",
    "ATTRS_INSTALLED",
    "ATTRS_NOTHING_STUB",
    "BCRYPT_INSTALLED",
    "CATTRS_INSTALLED",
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
    "SQLModelBase",
    "SQLModelBaseLike",
    "Struct",
    "StructLike",
    "T",
    "T_co",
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
    "is_struct",
    "is_struct_stub",
    "is_struct_type",
    "is_struct_type_stub",
    "msgspec_asdict",
    "msgspec_asdict_stub",
    "msgspec_fields",
    "msgspec_fields_stub",
)

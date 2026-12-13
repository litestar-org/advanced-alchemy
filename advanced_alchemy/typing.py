# pyright: reportUnsupportedDunderAll=false
"""Public type shims and feature-detection flags for optional dependencies.

Provides feature-detection flags and lazily resolved shim types used across
the package when optional libraries (pydantic, msgspec, attrs, cattrs,
litestar, sqlmodel, numpy, uuid-utils) are not installed.
"""

import enum
from dataclasses import dataclass
from importlib.util import find_spec
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    ClassVar,
    Generic,
    Optional,
    Protocol,
    Union,
    cast,
    runtime_checkable,
)

from typing_extensions import Literal, TypeGuard, TypeVar, dataclass_transform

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

T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)


@runtime_checkable
class DataclassProtocol(Protocol):
    """Protocol for instance checking dataclasses."""

    __dataclass_fields__: "ClassVar[dict[str, Any]]"


@runtime_checkable
class _DictProtocol(Protocol):
    """Protocol for objects with a ``__dict__`` attribute."""

    __dict__: dict[str, Any]


if TYPE_CHECKING:
    DictProtocol = _DictProtocol


class SQLModelBaseLike:
    """Placeholder for ``sqlmodel.SQLModel`` when the package is not installed.

    Declares the same structural attributes as :class:`ModelProtocol`
    so that type checkers can see SQLModel ``table=True`` models as
    protocol-compatible without requiring the real SQLModel package.
    """

    if TYPE_CHECKING:
        __table__: "ClassVar[FromClause]"
        __mapper__: "ClassVar[Mapper[Any]]"

    model_fields: ClassVar[dict[str, Any]] = {}


class BaseModelLike:
    """Placeholder implementation for Pydantic models."""

    model_fields: ClassVar[dict[str, Any]] = {}
    __slots__ = ("__dict__", "__pydantic_extra__", "__pydantic_fields_set__", "__pydantic_private__")

    def __init__(self, **data: Any) -> None:
        for key, value in data.items():
            setattr(self, key, value)

    def model_dump(
        self,
        /,
        *,
        include: "Optional[Any]" = None,
        exclude: "Optional[Any]" = None,
        context: "Optional[Any]" = None,
        by_alias: bool = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
        exclude_none: bool = False,
        round_trip: bool = False,
        warnings: "Union[bool, Literal['none', 'warn', 'error']]" = True,
        serialize_as_any: bool = False,
    ) -> "dict[str, Any]":
        """Placeholder implementation."""
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}

    def model_dump_json(
        self,
        /,
        *,
        include: "Optional[Any]" = None,
        exclude: "Optional[Any]" = None,
        context: "Optional[Any]" = None,
        by_alias: bool = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
        exclude_none: bool = False,
        round_trip: bool = False,
        warnings: "Union[bool, Literal['none', 'warn', 'error']]" = True,
        serialize_as_any: bool = False,
    ) -> str:
        """Placeholder implementation."""
        return "{}"


class _TypeAdapterStub(Generic[T]):
    """Placeholder implementation for ``pydantic.TypeAdapter``."""

    def __init__(
        self,
        type: Any,  # noqa: A002
        *,
        config: "Optional[Any]" = None,
        _parent_depth: int = 2,
        module: "Optional[str]" = None,
    ) -> None:
        """Initialize."""
        self._type = type

    def validate_python(
        self,
        object: Any,  # noqa: A002
        /,
        *,
        strict: "Optional[bool]" = None,
        from_attributes: "Optional[bool]" = None,
        context: "Optional[dict[str, Any]]" = None,
        experimental_allow_partial: "Union[bool, Literal['off', 'on', 'trailing-strings']]" = False,
    ) -> T:
        """Validate Python object."""
        return cast("T", object)


class TypeAdapterProtocol(Protocol[T_co]):
    """Structural protocol satisfied by Pydantic ``TypeAdapter`` and ``_TypeAdapterStub``."""

    def validate_python(
        self,
        object: Any,  # noqa: A002
        /,
        *,
        strict: "Optional[bool]" = ...,
        from_attributes: "Optional[bool]" = ...,
        context: "Optional[dict[str, Any]]" = ...,
        experimental_allow_partial: "Union[bool, Literal['off', 'on', 'trailing-strings']]" = ...,
    ) -> T_co:
        """Validate a Python object against the adapted type."""
        ...


@dataclass
class _FailFastStub:
    """Placeholder implementation for ``pydantic.FailFast``."""

    fail_fast: bool = True


class _StructMetaStub(type):
    """Placeholder metaclass for ``msgspec.Struct``."""


@dataclass_transform()
class StructLike(metaclass=_StructMetaStub):
    """Placeholder implementation for ``msgspec.Struct``."""

    __struct_fields__: ClassVar[tuple[str, ...]] = ()
    __slots__ = ()

    def __init__(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)


class _DecodeStubError(Exception):
    """Placeholder for ``msgspec.DecodeError``."""


class _ValidationStubError(_DecodeStubError):
    """Placeholder for ``msgspec.ValidationError``."""


class _NoDefaultStubEnum(enum.Enum):
    NODEFAULT = "NODEFAULT"


_NODEFAULT_STUB = _NoDefaultStubEnum.NODEFAULT


def _msgspec_fields_stub(_type_or_instance: Any) -> "tuple[Any, ...]":
    """Placeholder for ``msgspec.structs.fields``."""
    return ()


def _is_struct_stub(obj: Any) -> "TypeGuard[StructLike]":
    """Check whether ``obj`` is a ``Struct`` instance."""
    return isinstance(obj, StructLike)


def _is_struct_type_stub(tp: Any) -> "TypeGuard[type[StructLike]]":
    """Check whether ``tp`` is a ``Struct`` subclass."""
    return isinstance(tp, type) and issubclass(tp, StructLike)


def _convert_stub(
    obj: Any,  # noqa: ARG001
    type: Any,  # noqa: A002,ARG001
    *,
    strict: bool = True,  # noqa: ARG001
    from_attributes: bool = False,  # noqa: ARG001
    dec_hook: "Optional[Any]" = None,  # noqa: ARG001
    builtin_types: "Optional[Any]" = None,  # noqa: ARG001
    str_keys: bool = False,  # noqa: ARG001
) -> Any:
    """Placeholder implementation for ``msgspec.convert``."""
    return {}


def _msgspec_asdict_stub(struct: Any) -> "dict[str, Any]":
    """Collect the set fields of a struct-like object without ``msgspec``."""
    return {name: getattr(struct, name) for name in struct.__struct_fields__ if hasattr(struct, name)}


class _UnsetTypeStub(enum.Enum):
    UNSET = "UNSET"


_UNSET_STUB = _UnsetTypeStub.UNSET


@runtime_checkable
class DTODataLike(Protocol[T]):
    """Placeholder implementation for ``litestar.dto.data_structures.DTOData``."""

    __slots__ = ("_backend", "_data_as_builtins")

    def __init__(self, backend: Any, data_as_builtins: Any) -> None:
        """Initialize."""

    def create_instance(self, **kwargs: Any) -> T:
        """Create an instance from field values."""
        return cast("T", kwargs)

    def update_instance(self, instance: T, **kwargs: Any) -> T:
        """Update instance."""
        return cast("T", kwargs)

    def as_builtins(self) -> Any:
        """Convert to builtins."""
        return {}


@dataclass_transform()
class AttrsLike:
    """Placeholder implementation for attrs classes."""

    __attrs_attrs__: ClassVar[tuple[Any, ...]] = ()
    __slots__ = ()

    def __init__(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}()"


def _attrs_asdict_stub(*args: Any, **kwargs: Any) -> "dict[str, Any]":  # noqa: ARG001
    """Placeholder implementation for ``attrs.asdict``."""
    return {}


def _attrs_fields_stub(*args: Any, **kwargs: Any) -> "tuple[Any, ...]":  # noqa: ARG001
    """Placeholder implementation for ``attrs.fields``."""
    return ()


def _attrs_has_stub(*args: Any, **kwargs: Any) -> bool:  # noqa: ARG001
    """Placeholder implementation for ``attrs.has``."""
    return False


class _AttrsNothingStub:
    """Placeholder for ``attrs.NOTHING`` sentinel value."""

    def __repr__(self) -> str:
        return "NOTHING"


_ATTRS_NOTHING_STUB = _AttrsNothingStub()


class _CattrsStructureHandlerNotFoundStubError(Exception):
    """Placeholder implementation for ``cattrs.errors.StructureHandlerNotFoundError``."""


def _cattrs_unstructure_stub(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
    """Placeholder implementation for ``cattrs.unstructure``."""
    return {}


def _cattrs_structure_stub(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
    """Placeholder implementation for ``cattrs.structure``."""
    return {}


class _UUIDUtilsStub:
    """Placeholder implementation for ``uuid_utils.UUID``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


if TYPE_CHECKING:
    from sqlalchemy.orm import Mapper
    from sqlalchemy.sql import FromClause

    try:
        from attrs import NOTHING as attrs_nothing  # noqa: N811
        from attrs import AttrsInstance  # pyright: ignore[reportAttributeAccessIssue,reportUnknownVariableType]
        from attrs import asdict as attrs_asdict
        from attrs import fields as attrs_fields
        from attrs import has as attrs_has
    except ImportError:
        AttrsInstance = AttrsLike  # type: ignore[misc]
        attrs_nothing = _ATTRS_NOTHING_STUB  # type: ignore[assignment]
        attrs_asdict = _attrs_asdict_stub
        attrs_fields = _attrs_fields_stub
        attrs_has = _attrs_has_stub  # type: ignore[assignment]

    cattrs_global_converter: Any
    try:
        from cattrs import global_converter as _cattrs_global_converter
        from cattrs import structure as cattrs_structure
        from cattrs import unstructure as cattrs_unstructure
        from cattrs.errors import StructureHandlerNotFoundError as CattrsStructureHandlerNotFoundError

        cattrs_global_converter = _cattrs_global_converter
    except ImportError:
        cattrs_global_converter = None
        cattrs_structure = _cattrs_structure_stub
        cattrs_unstructure = _cattrs_unstructure_stub
        CattrsStructureHandlerNotFoundError = _CattrsStructureHandlerNotFoundStubError  # type: ignore[misc,assignment]

    try:
        from litestar.dto.data_structures import DTOData  # pyright: ignore[reportUnknownVariableType]
    except ImportError:
        DTOData = DTODataLike  # type: ignore[misc,assignment]

    try:
        from msgspec import NODEFAULT, UNSET, DecodeError, Struct, UnsetType, ValidationError, convert
        from msgspec.inspect import is_struct, is_struct_type
        from msgspec.structs import asdict as msgspec_asdict
        from msgspec.structs import fields as msgspec_fields
    except ImportError:
        Struct = StructLike  # type: ignore[misc,assignment]
        DecodeError = _DecodeStubError  # type: ignore[misc,assignment]
        ValidationError = _ValidationStubError  # type: ignore[misc,assignment]
        UnsetType = _UnsetTypeStub  # type: ignore[misc,assignment]
        NODEFAULT = _NODEFAULT_STUB  # type: ignore[misc,assignment]
        UNSET = _UNSET_STUB  # type: ignore[misc,assignment]
        convert = _convert_stub
        msgspec_asdict = _msgspec_asdict_stub
        msgspec_fields = _msgspec_fields_stub  # type: ignore[assignment]
        is_struct = _is_struct_stub  # type: ignore[assignment]
        is_struct_type = _is_struct_type_stub  # type: ignore[assignment]

    try:
        from pydantic import BaseModel, FailFast, TypeAdapter
    except ImportError:
        BaseModel = BaseModelLike  # type: ignore[misc,assignment]
        FailFast = _FailFastStub  # type: ignore[misc,assignment]
        TypeAdapter = _TypeAdapterStub  # type: ignore[misc,assignment]

    PYDANTIC_MISSING: Any

    try:
        from sqlmodel import SQLModel as SQLModelBase
    except ImportError:
        SQLModelBase = SQLModelBaseLike  # type: ignore[misc,assignment]

    UUIDUtils = _UUIDUtilsStub


def _load_sqlmodel_shims() -> "dict[str, Any]":
    if SQLMODEL_INSTALLED:
        try:
            from sqlmodel import SQLModel as _RealSQLModel
        except ImportError:
            pass
        else:
            return {"SQLModelBase": _RealSQLModel}
    return {"SQLModelBase": SQLModelBaseLike}


def _load_pydantic_shims() -> "dict[str, Any]":
    try:
        from pydantic import BaseModel as _RealBaseModel
        from pydantic import FailFast as _RealFailFast
        from pydantic import TypeAdapter as _RealTypeAdapter
    except ImportError:
        return {
            "BaseModel": BaseModelLike,
            "TypeAdapter": _TypeAdapterStub,
            "FailFast": _FailFastStub,
            "PYDANTIC_MISSING": None,
        }
    pydantic_missing: Any = None
    try:
        from pydantic import MISSING as _REAL_PYDANTIC_MISSING

        pydantic_missing = _REAL_PYDANTIC_MISSING
    except ImportError:
        try:
            from pydantic.experimental.missing_sentinel import MISSING as _EXPERIMENTAL_PYDANTIC_MISSING

            pydantic_missing = _EXPERIMENTAL_PYDANTIC_MISSING
        except ImportError:
            pydantic_missing = None
    return {
        "BaseModel": _RealBaseModel,
        "TypeAdapter": _RealTypeAdapter,
        "FailFast": _RealFailFast,
        "PYDANTIC_MISSING": pydantic_missing,
    }


def _load_msgspec_shims() -> "dict[str, Any]":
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
    except ImportError:
        return {
            "Struct": StructLike,
            "DecodeError": _DecodeStubError,
            "ValidationError": _ValidationStubError,
            "NODEFAULT": _NODEFAULT_STUB,
            "UnsetType": _UnsetTypeStub,
            "UNSET": _UNSET_STUB,
            "convert": _convert_stub,
            "msgspec_asdict": _msgspec_asdict_stub,
            "msgspec_fields": _msgspec_fields_stub,
            "is_struct": _is_struct_stub,
            "is_struct_type": _is_struct_type_stub,
        }

    is_struct_fn: Any
    is_struct_type_fn: Any
    try:
        from msgspec.inspect import is_struct as _real_is_struct
        from msgspec.inspect import is_struct_type as _real_is_struct_type
    except ImportError:

        def _fallback_is_struct(obj: Any) -> "TypeGuard[_RealStruct]":
            return isinstance(obj, _RealStruct)

        def _fallback_is_struct_type(tp: Any) -> "TypeGuard[type[_RealStruct]]":
            return isinstance(tp, type) and issubclass(tp, _RealStruct)

        is_struct_fn = _fallback_is_struct
        is_struct_type_fn = _fallback_is_struct_type
    else:
        is_struct_fn = _real_is_struct
        is_struct_type_fn = _real_is_struct_type

    return {
        "Struct": _RealStruct,
        "DecodeError": _RealDecodeError,
        "ValidationError": _RealValidationError,
        "NODEFAULT": _REAL_NODEFAULT,
        "UnsetType": _RealUnsetType,
        "UNSET": _REAL_UNSET,
        "convert": _real_convert,
        "msgspec_asdict": _real_msgspec_asdict,
        "msgspec_fields": _real_msgspec_fields,
        "is_struct": is_struct_fn,
        "is_struct_type": is_struct_type_fn,
    }


def _load_litestar_shims() -> "dict[str, Any]":
    try:
        from litestar.dto.data_structures import DTOData as _RealDTOData  # pyright: ignore[reportUnknownVariableType]
    except ImportError:
        return {"DTOData": DTODataLike}
    return {"DTOData": _RealDTOData}


def _load_attrs_shims() -> "dict[str, Any]":
    try:
        from attrs import NOTHING as _REAL_ATTRS_NOTHING
        from attrs import (
            AttrsInstance as _RealAttrsInstance,  # pyright: ignore[reportAttributeAccessIssue,reportUnknownVariableType]
        )
        from attrs import asdict as _real_attrs_asdict
        from attrs import fields as _real_attrs_fields
        from attrs import has as _real_attrs_has
    except ImportError:
        return {
            "AttrsInstance": AttrsLike,
            "attrs_asdict": _attrs_asdict_stub,
            "attrs_fields": _attrs_fields_stub,
            "attrs_has": _attrs_has_stub,
            "attrs_nothing": _ATTRS_NOTHING_STUB,
        }
    return {
        "AttrsInstance": _RealAttrsInstance,
        "attrs_asdict": _real_attrs_asdict,
        "attrs_fields": _real_attrs_fields,
        "attrs_has": _real_attrs_has,
        "attrs_nothing": _REAL_ATTRS_NOTHING,
    }


def _load_cattrs_shims() -> "dict[str, Any]":
    try:
        from cattrs import global_converter as _real_cattrs_global_converter
        from cattrs import structure as _real_cattrs_structure
        from cattrs import unstructure as _real_cattrs_unstructure
        from cattrs.errors import StructureHandlerNotFoundError as _RealCattrsStructureHandlerNotFoundError
    except ImportError:
        return {
            "cattrs_global_converter": None,
            "CattrsStructureHandlerNotFoundError": _CattrsStructureHandlerNotFoundStubError,
            "cattrs_structure": _cattrs_structure_stub,
            "cattrs_unstructure": _cattrs_unstructure_stub,
        }
    return {
        "cattrs_global_converter": _real_cattrs_global_converter,
        "CattrsStructureHandlerNotFoundError": _RealCattrsStructureHandlerNotFoundError,
        "cattrs_structure": _real_cattrs_structure,
        "cattrs_unstructure": _real_cattrs_unstructure,
    }


def _load_uuid_utils_shims() -> "dict[str, Any]":
    try:
        import uuid_utils as _uuid_utils  # pyright: ignore[reportMissingImports]
    except ImportError:
        return {"UUIDUtils": _UUIDUtilsStub}
    else:
        return {"UUIDUtils": _uuid_utils.UUID}  # pyright: ignore[reportUnknownMemberType]


_SHIM_GROUP_LOADERS: "dict[str, Callable[[], dict[str, Any]]]" = {
    "SQLModelBase": _load_sqlmodel_shims,
    "BaseModel": _load_pydantic_shims,
    "TypeAdapter": _load_pydantic_shims,
    "FailFast": _load_pydantic_shims,
    "PYDANTIC_MISSING": _load_pydantic_shims,
    "Struct": _load_msgspec_shims,
    "DecodeError": _load_msgspec_shims,
    "ValidationError": _load_msgspec_shims,
    "NODEFAULT": _load_msgspec_shims,
    "UnsetType": _load_msgspec_shims,
    "UNSET": _load_msgspec_shims,
    "convert": _load_msgspec_shims,
    "msgspec_asdict": _load_msgspec_shims,
    "msgspec_fields": _load_msgspec_shims,
    "is_struct": _load_msgspec_shims,
    "is_struct_type": _load_msgspec_shims,
    "DTOData": _load_litestar_shims,
    "AttrsInstance": _load_attrs_shims,
    "attrs_asdict": _load_attrs_shims,
    "attrs_fields": _load_attrs_shims,
    "attrs_has": _load_attrs_shims,
    "attrs_nothing": _load_attrs_shims,
    "cattrs_global_converter": _load_cattrs_shims,
    "CattrsStructureHandlerNotFoundError": _load_cattrs_shims,
    "cattrs_structure": _load_cattrs_shims,
    "cattrs_unstructure": _load_cattrs_shims,
    "UUIDUtils": _load_uuid_utils_shims,
}


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        if name == "DictProtocol":
            from advanced_alchemy.utils.deprecation import warn_deprecation

            warn_deprecation(
                version="1.11.0",
                removal_in="2.0.0",
                deprecated_name=f"{__name__}.DictProtocol",
                kind="import",
                alternative="advanced_alchemy.utils.serialization.has_dict_attribute",
            )
            return _DictProtocol
        loader = _SHIM_GROUP_LOADERS.get(name)
        if loader is not None:
            loaded = loader()
            globals().update(loaded)
            return loaded[name]
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)


def __dir__() -> "list[str]":
    return sorted(set(globals()) | set(__all__))


__all__ = (
    "ARGON2_INSTALLED",
    "ATTRS_INSTALLED",
    "BCRYPT_INSTALLED",
    "CATTRS_INSTALLED",
    "CRYPTOGRAPHY_INSTALLED",
    "LITESTAR_INSTALLED",
    "MSGSPEC_INSTALLED",
    "NODEFAULT",
    "NUMPY_INSTALLED",
    "ORJSON_INSTALLED",
    "PASSLIB_INSTALLED",
    "PWDLIB_INSTALLED",
    "PYDANTIC_INSTALLED",
    "PYDANTIC_MISSING",
    "PYOTP_INSTALLED",
    "SQLMODEL_INSTALLED",
    "UNSET",
    "UUID_UTILS_INSTALLED",
    "AttrsInstance",
    "AttrsLike",
    "BaseModel",
    "BaseModelLike",
    "CattrsStructureHandlerNotFoundError",
    "DTOData",
    "DTODataLike",
    "DataclassProtocol",
    "DecodeError",
    "DictProtocol",
    "FailFast",
    "SQLModelBase",
    "SQLModelBaseLike",
    "Struct",
    "StructLike",
    "T",
    "T_co",
    "TypeAdapter",
    "TypeAdapterProtocol",
    "UUIDUtils",
    "UnsetType",
    "ValidationError",
    "attrs_asdict",
    "attrs_fields",
    "attrs_has",
    "attrs_nothing",
    "cattrs_global_converter",
    "cattrs_structure",
    "cattrs_unstructure",
    "convert",
    "is_struct",
    "is_struct_type",
    "msgspec_asdict",
    "msgspec_fields",
)

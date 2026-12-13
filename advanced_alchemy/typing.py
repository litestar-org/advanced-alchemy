# pyright: reportUnsupportedDunderAll=false
"""Public type shims for optional dependencies.

Re-exports foundational stub types so that internal and external code
can ``from advanced_alchemy.typing import SQLModelBase`` (or any other
shim) without reaching into private modules.
"""

from typing import Any

from advanced_alchemy._typing import (
    ARGON2_INSTALLED,
    ATTRS_INSTALLED,
    BCRYPT_INSTALLED,
    CATTRS_INSTALLED,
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
    SQLMODEL_INSTALLED,
    UNSET,
    UUID_UTILS_INSTALLED,
    AttrsInstance,
    AttrsLike,
    BaseModel,
    BaseModelLike,
    CattrsStructureHandlerNotFoundError,
    DataclassProtocol,
    DecodeError,
    DTOData,
    DTODataLike,
    FailFast,
    SQLModelBase,
    SQLModelBaseLike,
    Struct,
    StructLike,
    T,
    T_co,
    TypeAdapter,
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
    is_struct,
    is_struct_type,
    msgspec_asdict,
    msgspec_fields,
)

__all__ = (  # noqa: F822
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


def __getattr__(name: str) -> Any:
    if name != "DictProtocol":
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)

    from advanced_alchemy._typing import DictProtocol
    from advanced_alchemy.utils.deprecation import warn_deprecation

    warn_deprecation(
        version="1.11.0",
        removal_in="2.0.0",
        deprecated_name=f"{__name__}.DictProtocol",
        kind="import",
        alternative="advanced_alchemy.utils.serialization.has_dict_attribute",
    )
    return DictProtocol

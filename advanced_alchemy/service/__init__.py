import importlib
from typing import TYPE_CHECKING, Any

from advanced_alchemy.repository import (
    DEFAULT_ERROR_MESSAGE_TEMPLATES,
    Empty,
    EmptyType,
    ErrorMessages,
    LoadSpec,
    ModelOrRowMappingT,
    ModelT,
    OrderingPair,
    model_from_dict,
)
from advanced_alchemy.service._async import (
    SQLAlchemyAsyncQueryService,
    SQLAlchemyAsyncRepositoryReadService,
    SQLAlchemyAsyncRepositoryService,
)
from advanced_alchemy.service._group import ServiceGroup
from advanced_alchemy.service._sync import (
    SQLAlchemySyncQueryService,
    SQLAlchemySyncRepositoryReadService,
    SQLAlchemySyncRepositoryService,
)
from advanced_alchemy.service._util import ResultConverter, find_filter
from advanced_alchemy.service.pagination import CursorPagination, OffsetPagination, Pagination
from advanced_alchemy.typing import ATTRS_INSTALLED
from advanced_alchemy.utils.serialization import (
    FilterTypeT,
    ModelDictListT,
    ModelDictT,
    ModelDTOT,
    SchemaDumpConfig,
    SupportedSchemaModel,
    is_attrs_instance,
    is_attrs_instance_with_field,
    is_attrs_instance_without_field,
    is_attrs_schema,
    is_dict,
    is_dict_with_field,
    is_dict_without_field,
    is_dto_data,
    is_msgspec_struct,
    is_msgspec_struct_with_field,
    is_msgspec_struct_without_field,
    is_pydantic_model,
    is_pydantic_model_with_field,
    is_pydantic_model_without_field,
    is_schema,
    is_schema_or_dict,
    is_schema_or_dict_with_field,
    is_schema_or_dict_without_field,
    is_schema_with_field,
    is_schema_without_field,
    is_sqlmodel_table_model,
    schema_dump,
)

if TYPE_CHECKING:
    from advanced_alchemy.utils.serialization import AttrsInstance, fields

__all__ = (
    "ATTRS_INSTALLED",
    "DEFAULT_ERROR_MESSAGE_TEMPLATES",
    "AttrsInstance",
    "CursorPagination",
    "Empty",
    "EmptyType",
    "ErrorMessages",
    "FilterTypeT",
    "LoadSpec",
    "ModelDTOT",
    "ModelDictListT",
    "ModelDictT",
    "ModelOrRowMappingT",
    "ModelT",
    "OffsetPagination",
    "OrderingPair",
    "Pagination",
    "ResultConverter",
    "SQLAlchemyAsyncQueryService",
    "SQLAlchemyAsyncRepositoryReadService",
    "SQLAlchemyAsyncRepositoryService",
    "SQLAlchemySyncQueryService",
    "SQLAlchemySyncRepositoryReadService",
    "SQLAlchemySyncRepositoryService",
    "SchemaDumpConfig",
    "ServiceGroup",
    "SupportedSchemaModel",
    "fields",
    "find_filter",
    "is_attrs_instance",
    "is_attrs_instance_with_field",
    "is_attrs_instance_without_field",
    "is_attrs_schema",
    "is_dict",
    "is_dict_with_field",
    "is_dict_without_field",
    "is_dto_data",
    "is_msgspec_struct",
    "is_msgspec_struct_with_field",
    "is_msgspec_struct_without_field",
    "is_pydantic_model",
    "is_pydantic_model_with_field",
    "is_pydantic_model_without_field",
    "is_schema",
    "is_schema_or_dict",
    "is_schema_or_dict_with_field",
    "is_schema_or_dict_without_field",
    "is_schema_with_field",
    "is_schema_without_field",
    "is_sqlmodel_table_model",
    "model_from_dict",
    "schema_dump",
)

_LAZY_ATTRS: "dict[str, str]" = {
    "AttrsInstance": "advanced_alchemy.utils.serialization",
    "fields": "advanced_alchemy.utils.serialization",
}

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        module_path = _LAZY_ATTRS.get(name)
        if module_path is not None:
            module = importlib.import_module(module_path)
            value = getattr(module, name)
            globals()[name] = value
            return value
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)


def __dir__() -> "list[str]":
    return sorted(set(globals()) | set(__all__))

"""Service object implementation for SQLAlchemy.

RepositoryService object is generic on the domain model type which
should be a SQLAlchemy model.
"""

import datetime as dt
import sys
import types
from collections.abc import Mapping, Sequence
from dataclasses import fields as dataclass_fields
from decimal import Decimal
from functools import lru_cache, partial
from pathlib import Path, PurePath
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Callable,
    Literal,
    Optional,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
    overload,
)
from uuid import UUID

from sqlalchemy.engine.row import Row
from typing_extensions import is_typeddict

import advanced_alchemy.typing as aa_typing
from advanced_alchemy.exceptions import AdvancedAlchemyError, ImproperConfigurationError
from advanced_alchemy.filters import CursorFilter, FilterSet, LimitOffsetFilter, StatementFilter
from advanced_alchemy.repository._util import (
    ModelRepositoryMixin,
    is_mapped_model_class,
    resolve_generic_type_args,
)
from advanced_alchemy.repository.typing import PrimaryKeyType
from advanced_alchemy.service.pagination import CursorPagination, OffsetPagination
from advanced_alchemy.typing import (
    ATTRS_INSTALLED,
    CATTRS_INSTALLED,
    MSGSPEC_INSTALLED,
    PYDANTIC_INSTALLED,
    UUID_UTILS_INSTALLED,
)
from advanced_alchemy.utils.serialization import (
    FilterTypeT,
    ModelDTOT,
    get_type_adapter,
    is_attrs_schema,
    is_dataclass,
    schema_dump,
)

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement, RowMapping

    from advanced_alchemy.base import ModelProtocol
    from advanced_alchemy.repository.typing import ModelOrRowMappingT

__all__ = ("ResultConverter", "configure_service_subclass", "find_filter", "resolve_item_ids")

_MISSING: Any = object()
_NONE_TYPE: Any = type(None)
_UNION_TYPE: Any = getattr(types, "UnionType", None)
_UNION_ORIGINS: "tuple[Any, ...]" = (Union, _UNION_TYPE) if _UNION_TYPE is not None else (Union,)


def _is_uuid_type(target_type: Any) -> bool:
    if not isinstance(target_type, type):
        return False
    if issubclass(target_type, UUID):
        return True
    return (
        UUID_UTILS_INSTALLED
        and sys.modules.get("uuid_utils") is not None
        and issubclass(target_type, aa_typing.UUIDUtils)
    )


def _decode_uuid_type(target_type: Any, value: Any) -> Any:
    hex_val = getattr(value, "hex", None)
    if isinstance(hex_val, str):
        return target_type(hex_val)
    return target_type(value)


DEFAULT_TYPE_DECODERS: list[tuple[Callable[[Any], bool], Callable[[Any, Any], Any]]] = [
    (_is_uuid_type, _decode_uuid_type),
]


def configure_service_subclass(cls: type[Any], service_base: type[Any], default_repo_base: type[Any]) -> None:
    """Resolve and attach generic model and repository types on a service subclass."""
    args = resolve_generic_type_args(cls, service_base)
    model_cls: Optional[type[Any]] = (
        args[0] if len(args) >= 1 and is_mapped_model_class(args[0]) else getattr(cls, "_model_type", None)
    )
    raw_repo = args[1] if len(args) > 1 else None
    origin_repo = get_origin(raw_repo)
    candidate_repo: Any = origin_repo if isinstance(origin_repo, type) else raw_repo
    repo_cls = (
        cast("type[Any]", candidate_repo)
        if isinstance(candidate_repo, type) and issubclass(candidate_repo, ModelRepositoryMixin)
        else None
    )
    if model_cls is None and repo_cls is not None:
        repo_args = get_args(raw_repo)
        model_cls = (
            repo_args[0] if repo_args and is_mapped_model_class(repo_args[0]) else getattr(repo_cls, "model_type", None)
        )
    if model_cls is not None and "_model_type" not in cls.__dict__:
        cls._model_type = model_cls
    if "repository_type" in cls.__dict__ and cls.__dict__["repository_type"] is not None:
        return
    inherited_repo = getattr(cls, "repository_type", None)
    if (
        inherited_repo is not None
        and (repo_cls is None or repo_cls is inherited_repo)
        and (model_cls is None or getattr(inherited_repo, "model_type", None) in {None, model_cls})
    ):
        return
    if repo_cls is not None:
        if getattr(repo_cls, "model_type", None) is not None or model_cls is None:
            cls.repository_type = repo_cls
        else:
            cls.repository_type = type(
                f"{model_cls.__name__}{repo_cls.__name__}",
                (repo_cls,),
                {
                    "model_type": model_cls,
                    "__module__": cls.__module__,
                    "__qualname__": f"{cls.__qualname__}.{model_cls.__name__}{repo_cls.__name__}",
                },
            )
    elif model_cls is not None:
        cls.repository_type = type(
            f"{model_cls.__name__}Repository",
            (default_repo_base,),
            {
                "model_type": model_cls,
                "__module__": cls.__module__,
                "__qualname__": f"{cls.__qualname__}.{model_cls.__name__}Repository",
            },
        )


def find_filter(
    filter_type: type[FilterTypeT],
    filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter]]",
) -> "Union[FilterTypeT, None]":
    """Get the filter specified by filter type from the filters.

    Args:
        filter_type: The type of filter to find.
        filters: filter types to apply to the query

    Returns:
        The match filter instance or None
    """
    for filter_ in filters:
        if isinstance(filter_, filter_type):
            return filter_
        if isinstance(filter_, FilterSet):
            nested = find_filter(filter_type, filter_.to_statement_filters())
            if nested is not None:
                return nested
    return None


def resolve_item_ids(
    item_ids: list[PrimaryKeyType],
    *,
    model_type: type[Any],
    repository: Any,
    id_attribute: Any = None,
) -> list[PrimaryKeyType]:
    """Resolve model instances in ``item_ids`` without copying id-only input."""
    resolved_item_ids: Optional[list[PrimaryKeyType]] = None
    for index, item in enumerate(item_ids):
        if isinstance(item, model_type):
            if resolved_item_ids is None:
                resolved_item_ids = item_ids[:index]
            if repository.has_composite_pk:
                resolved_item_ids.append(repository.get_primary_key_value(item))
            else:
                resolved_item_ids.append(repository.get_id_attribute_value(item=item, id_attribute=id_attribute))
        elif resolved_item_ids is not None:
            resolved_item_ids.append(item)
    return item_ids if resolved_item_ids is None else resolved_item_ids


class ResultConverter:
    """Simple mixin to help convert to a paginated response model.

    Single objects are transformed to the supplied schema type, and lists of objects are automatically transformed into an `OffsetPagination` response of the supplied schema type.

    Args:
        data: A database model instance or row mapping.
              Type: :class:`~advanced_alchemy.repository.typing.ModelOrRowMappingT`

    Returns:
        The converted schema object.
    """

    @overload
    def to_schema(
        self,
        data: "ModelOrRowMappingT",
        *,
        schema_type: None = None,
    ) -> "ModelOrRowMappingT": ...

    @overload
    def to_schema(
        self,
        data: "Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any]]",
        *,
        schema_type: "type[ModelDTOT]",
    ) -> "ModelDTOT": ...

    @overload
    def to_schema(
        self,
        data: "ModelOrRowMappingT",
        total: "Optional[int]" = None,
        *,
        schema_type: None = None,
    ) -> "ModelOrRowMappingT": ...

    @overload
    def to_schema(
        self,
        data: "Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any]]",
        total: "Optional[int]" = None,
        *,
        schema_type: "type[ModelDTOT]",
    ) -> "ModelDTOT": ...

    @overload
    def to_schema(
        self,
        data: "ModelOrRowMappingT",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: None = None,
    ) -> "ModelOrRowMappingT": ...

    @overload
    def to_schema(
        self,
        data: "Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any]]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: "type[ModelDTOT]",
    ) -> "ModelDTOT": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[Row[Any]]",
        total: "int",
    ) -> "OffsetPagination[Row[Any]]": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[ModelOrRowMappingT]",
        *,
        schema_type: None = None,
    ) -> "OffsetPagination[ModelOrRowMappingT]": ...

    @overload
    def to_schema(
        self,
        data: "Union[Sequence[ModelProtocol], Sequence[RowMapping], Sequence[Row[Any]], Sequence[dict[str, Any]]]",
        *,
        schema_type: "type[ModelDTOT]",
    ) -> "OffsetPagination[ModelDTOT]": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[ModelOrRowMappingT]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: None = None,
    ) -> "OffsetPagination[ModelOrRowMappingT]": ...

    @overload
    def to_schema(
        self,
        data: "Union[Sequence[ModelProtocol], Sequence[RowMapping], Sequence[Row[Any]], Sequence[dict[str, Any]]]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: "type[ModelDTOT]",
    ) -> "OffsetPagination[ModelDTOT]": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[ModelOrRowMappingT]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: None = None,
        pagination_type: 'Literal["cursor"]',
    ) -> "CursorPagination[ModelOrRowMappingT]": ...

    @overload
    def to_schema(
        self,
        data: "Union[Sequence[ModelProtocol], Sequence[RowMapping], Sequence[Row[Any]], Sequence[dict[str, Any]]]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: "type[ModelDTOT]",
        pagination_type: 'Literal["cursor"]',
    ) -> "CursorPagination[ModelDTOT]": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[ModelOrRowMappingT]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: None = None,
        pagination_type: 'Literal["limit_offset"]',
    ) -> "OffsetPagination[ModelOrRowMappingT]": ...

    @overload
    def to_schema(
        self,
        data: "Union[Sequence[ModelProtocol], Sequence[RowMapping], Sequence[Row[Any]], Sequence[dict[str, Any]]]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: "type[ModelDTOT]",
        pagination_type: 'Literal["limit_offset"]',
    ) -> "OffsetPagination[ModelDTOT]": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[Optional[Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any]]]]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: Any,
        pagination_type: 'Literal["cursor"]',
    ) -> "CursorPagination[Any]": ...

    @overload
    def to_schema(
        self,
        data: "Sequence[Optional[Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any]]]]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: Any,
        pagination_type: 'Optional[Literal["limit_offset"]]' = None,
    ) -> "OffsetPagination[Any]": ...

    @overload
    def to_schema(
        self,
        data: "Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any], None]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: Any,
    ) -> Any: ...

    def to_schema(
        self,
        data: "Union[ModelOrRowMappingT, Sequence[ModelOrRowMappingT], Sequence[Optional[Union[ModelProtocol, RowMapping, Row[Any], dict[str, Any]]]], ModelProtocol, RowMapping, Row[Any], dict[str, Any], None]",
        total: "Optional[int]" = None,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter], None]" = None,
        *,
        schema_type: Any = None,
        pagination_type: 'Optional[Literal["limit_offset", "cursor"]]' = None,
    ) -> Any:
        """Convert the object to a response schema.

        When `schema_type` is None, the model is returned with no conversion.

        Args:
            data: The return from one of the service calls.
              Type: :class:`~advanced_alchemy.repository.typing.ModelOrRowMappingT`
            total: The total number of rows in the data.
            filters: :class:`~advanced_alchemy.filters.StatementFilter` | :class:`~sqlalchemy.sql.expression.ColumnElement` collection of route filters.
            schema_type: :class:`~advanced_alchemy.utils.serialization.ModelDTOT` Optional schema type to convert the data to.
                Dataclasses are converted with ``msgspec`` when it is installed, so values are coerced to the declared
                field types; Pydantic dataclasses are validated by Pydantic. Without ``msgspec``, the declared fields
                are read from each item and passed to the dataclass unchanged.
            pagination_type: Pagination container to build. Omitted, a :class:`~advanced_alchemy.filters.CursorFilter`
                in ``filters`` returns a :class:`~advanced_alchemy.service.pagination.CursorPagination` and anything
                else an :class:`~advanced_alchemy.service.pagination.OffsetPagination`. ``"cursor"`` and
                ``"limit_offset"`` require that container and give type checkers its exact type; ``total`` is
                ignored for cursor pages.

        Raises:
            AdvancedAlchemyError: If `schema_type` is not a valid Pydantic, Msgspec, attrs, or dataclass schema, or is not
                a dataclass and none of those libraries are installed.
            ImproperConfigurationError: If ``pagination_type`` does not match the pagination filter in ``filters``.

        Returns:
            :class:`~advanced_alchemy.base.ModelProtocol` | :class:`~sqlalchemy.engine.RowMapping` | :class:`~advanced_alchemy.service.pagination.OffsetPagination` | :class:`~advanced_alchemy.service.pagination.CursorPagination` | :class:`msgspec.Struct` | :class:`pydantic.BaseModel` | ``attrs`` class | dataclass
        """
        if filters is None:
            filters = []
        if filters or pagination_type is not None:
            cursor_page = self._to_cursor_page(data, filters, schema_type, pagination_type)
            if cursor_page is not None:
                return cursor_page
        if schema_type is None:
            if not _is_sequence_data(data):
                return cast("ModelOrRowMappingT", data)
            return cast(
                "OffsetPagination[ModelOrRowMappingT]",
                _create_pagination(cast("Sequence[ModelOrRowMappingT]", data), filters, total),
            )
        target_kind, unwrapped_schema = _get_schema_target(schema_type)
        if MSGSPEC_INSTALLED and target_kind in ("msgspec", "dataclass"):
            return _convert_with_msgspec(data, schema_type, filters, total)

        if PYDANTIC_INSTALLED and target_kind == "pydantic":
            if not _is_sequence_data(data):
                return get_type_adapter(schema_type).validate_python(data, from_attributes=True)
            validated_items = get_type_adapter(_get_list_schema_type(schema_type)).validate_python(
                data, from_attributes=True
            )
            return _create_pagination(validated_items, filters, total)
        if target_kind in ("dataclass", "pydantic_dataclass"):
            return _convert_to_dataclass(data, schema_type, unwrapped_schema, filters, total)
        if (CATTRS_INSTALLED or ATTRS_INSTALLED) and target_kind == "attrs":
            return _convert_to_attrs(data, schema_type, unwrapped_schema, filters, total)

        raise _unsupported_schema_type_error()

    def _to_cursor_page(
        self,
        data: Any,
        filters: "Union[Sequence[Union[StatementFilter, ColumnElement[bool]]], Sequence[StatementFilter]]",
        schema_type: "Optional[type[ModelDTOT]]",
        pagination_type: 'Optional[Literal["limit_offset", "cursor"]]',
    ) -> "Optional[CursorPagination[Any]]":
        """Build a cursor page when ``filters`` hold a :class:`CursorFilter`; reject mismatched pagination."""
        cursor_filter = find_filter(CursorFilter, filters)
        if pagination_type == "cursor":
            if cursor_filter is None:
                msg = 'pagination_type="cursor" requires a CursorFilter in filters'
                raise ImproperConfigurationError(msg)
            if not _is_sequence_data(data):
                msg = 'pagination_type="cursor" requires a sequence of rows'
                raise ImproperConfigurationError(msg)
        elif cursor_filter is None or not _is_sequence_data(data):
            return None
        elif pagination_type == "limit_offset":
            msg = 'filters contain a CursorFilter; pagination_type="limit_offset" cannot page its rows'
            raise ImproperConfigurationError(msg)
        rows = cast("Sequence[Any]", data)
        page = cursor_filter.build_page(rows, model=getattr(self, "model_type", None))
        items: Sequence[Any] = (
            page.items if schema_type is None else self.to_schema(list(page.items), schema_type=schema_type).items
        )
        return CursorPagination(
            items=items,
            limit=page.limit,
            next_cursor=page.next_cursor,
            previous_cursor=page.previous_cursor,
            has_next=page.has_next,
            has_previous=page.has_previous,
        )


def _is_sequence_data(data: Any) -> bool:
    """Return whether ``data`` is a sequence of items rather than a single SQLAlchemy ``Row``."""
    return isinstance(data, Sequence) and not isinstance(data, Row)


def _convert_to_attrs(
    data: Any,
    schema_type: Any,
    attrs_type: Any,
    filters: Any,
    total: "Optional[int]",
) -> Any:
    """Convert single items or sequences into an ``attrs`` schema target."""
    is_sequence = _is_sequence_data(data)
    allows_none = _allows_none(schema_type)
    if not is_sequence and data is None and allows_none:
        return None
    if CATTRS_INSTALLED:
        cattrs_converter = _get_cattrs_converter()
        if not is_sequence:
            return cattrs_converter.structure(schema_dump(data), schema_type)
        structured_items = cattrs_converter.structure(
            [schema_dump(item) for item in cast("Sequence[Any]", data)], _get_list_schema_type(schema_type)
        )
        return _create_pagination(structured_items, filters, total)

    field_names_attrs = _get_attrs_field_names(attrs_type)
    if not is_sequence:
        return _convert_attrs_item(data, attrs_type, field_names_attrs)
    converted_items = [
        None if (allows_none and item is None) else _convert_attrs_item(item, attrs_type, field_names_attrs)
        for item in cast("Sequence[Any]", data)
    ]
    return _create_pagination(converted_items, filters, total)


def _convert_with_msgspec(
    data: Any,
    schema_type: Any,
    filters: Any,
    total: "Optional[int]",
) -> Any:
    """Convert single items or sequences into a ``msgspec``-supported schema target."""
    is_sequence = _is_sequence_data(data)
    convert_target = _get_list_schema_type(schema_type) if is_sequence else schema_type
    try:
        converted = aa_typing.convert(
            obj=data,
            type=convert_target,
            from_attributes=True,
            dec_hook=_DEFAULT_MSGSPEC_DEC_HOOK,
        )
    except aa_typing.ValidationError:
        typeddict_plan = _collect_typeddict_conversion_plan(schema_type)
        if typeddict_plan is None:
            raise
        field_names, preserve_types, nested_plans = typeddict_plan
        normalized_data = (
            [
                _typeddict_item_to_dict(item, field_names, preserve_types, nested_plans)
                for item in cast("Sequence[Any]", data)
            ]
            if is_sequence
            else _typeddict_item_to_dict(data, field_names, preserve_types, nested_plans)
        )
        converted = aa_typing.convert(
            obj=normalized_data,
            type=convert_target,
            from_attributes=True,
            dec_hook=_DEFAULT_MSGSPEC_DEC_HOOK,
        )
    if not is_sequence:
        return converted
    return _create_pagination(converted, filters, total)


def _default_msgspec_deserializer(
    target_type: Any,
    value: Any,
    type_decoders: "Union[Sequence[tuple[Callable[[Any], bool], Callable[[Any, Any], Any]]], None]" = None,
) -> Any:  # pragma: no cover
    """Transform values non-natively supported by ``msgspec``.

    Args:
        target_type: Encountered type
        value: Value to coerce
        type_decoders: Optional sequence of type decoders

    Raises:
        NotImplementedError: If ``target_type`` is not handled by this deserializer
        TypeError: If conversion fails for a supported target type

    Returns:
        A ``msgspec``-supported type
    """
    try:
        if isinstance(target_type, type) and isinstance(value, target_type):
            return value

        if type_decoders:
            for predicate, decoder in type_decoders:
                if predicate(target_type):
                    return decoder(target_type, value)

        if isinstance(target_type, type) and issubclass(target_type, (Path, PurePath)):
            return target_type(value)
        if isinstance(target_type, type) and not is_typeddict(target_type):
            return target_type(value)
    except (aa_typing.DecodeError, NotImplementedError, aa_typing.ValidationError):
        raise
    except Exception as exc:
        msg = f"Unsupported type: {type(value)!r}"
        raise TypeError(msg) from exc

    msg = f"Unsupported target type: {target_type!r}"
    raise NotImplementedError(msg)


_DEFAULT_MSGSPEC_DEC_HOOK = partial(
    _default_msgspec_deserializer,
    type_decoders=DEFAULT_TYPE_DECODERS,
)


_CATTRS_SCALAR_TYPES: "tuple[type[Any], ...]" = (UUID, dt.datetime, dt.date, dt.time, dt.timedelta, Decimal)


def _structure_cattrs_scalar(value: Any, target_type: Any) -> Any:
    """Structure a scalar column value into ``target_type`` for ``cattrs``.

    Values that already have the target type, which is the case for anything loaded
    from the database, are returned unchanged.

    Args:
        value: The value to structure.
        target_type: The scalar type declared on the attrs field.

    Returns:
        ``value`` as an instance of ``target_type``.
    """
    if isinstance(value, target_type):
        return value
    if isinstance(value, str) and hasattr(target_type, "fromisoformat"):
        return target_type.fromisoformat(value)
    if target_type is dt.timedelta:
        return dt.timedelta(seconds=float(value))
    constructor: Callable[[Any], Any] = target_type
    return constructor(value)


@lru_cache(maxsize=1)
def _get_cattrs_converter() -> Any:
    """Return the ``cattrs`` converter used to build attrs schemas.

    The converter is a copy of the ``cattrs`` global converter taken on first use, so
    hooks registered on the global converter beforehand are honored. Structure hooks
    are added for the scalar column types ``cattrs`` has no built-in handler for.

    Returns:
        A configured ``cattrs`` converter.
    """
    converter = aa_typing.cattrs_global_converter.copy()
    for scalar_type in _CATTRS_SCALAR_TYPES:
        try:
            converter.get_structure_hook(scalar_type)
        except aa_typing.CattrsStructureHandlerNotFoundError:
            converter.register_structure_hook(scalar_type, _structure_cattrs_scalar)
    return converter


@lru_cache(maxsize=256)
def _get_list_schema_type_cached(schema_type: Any) -> Any:
    """Return and cache ``list[schema_type]`` generic alias."""
    return list[schema_type]


def _get_list_schema_type(schema_type: Any) -> Any:
    """Return ``list[schema_type]`` without failing when ``schema_type`` is unhashable."""
    try:
        return _get_list_schema_type_cached(schema_type)
    except TypeError:
        return list[schema_type]


@lru_cache(maxsize=128)
def _get_attrs_field_names(schema_type: "type[Any]") -> "set[str]":
    """Get and cache the field names for a given attrs class.

    Args:
        schema_type: attrs class to get field names for.

    Returns:
        Set of field names for the attrs class.
    """
    if ATTRS_INSTALLED and is_attrs_schema(schema_type):
        return {field.name for field in aa_typing.attrs_fields(schema_type)}
    return set()


def _convert_attrs_item(item: Any, schema_type: "type[ModelDTOT]", field_names: "set[str]") -> "ModelDTOT":
    """Convert a single item to attrs schema using cached field names.

    Args:
        item: Item to convert.
        schema_type: Target attrs schema type.
        field_names: Cached set of field names.

    Returns:
        Converted attrs instance.
    """
    item_dict = schema_dump(item)
    filtered_dict = {k: v for k, v in item_dict.items() if k in field_names}
    converted: Any = schema_type(**filtered_dict)
    return cast("ModelDTOT", converted)


def _unsupported_schema_type_error() -> AdvancedAlchemyError:
    """Build the error raised when ``to_schema`` cannot convert to the requested ``schema_type``.

    Returns:
        The error naming the missing libraries, or the supported schema kinds when one is installed.
    """
    if not MSGSPEC_INSTALLED and not PYDANTIC_INSTALLED and not ATTRS_INSTALLED:
        return AdvancedAlchemyError("Unsupported schema_type; pass a dataclass or install Msgspec, Pydantic, or attrs.")
    return AdvancedAlchemyError("`schema_type` should be a valid Pydantic, Msgspec, attrs, or dataclass schema")


def _unwrap_schema_type(schema_type: Any) -> Any:
    """Unwrap ``Annotated``, generic aliases, and ``Optional`` wrappers to their target schema class."""
    current = schema_type
    while True:
        origin = get_origin(current)
        if origin is Annotated:
            args = get_args(current)
            if args:
                current = args[0]
                continue
        if origin in _UNION_ORIGINS:
            non_none = [arg for arg in get_args(current) if arg is not _NONE_TYPE]
            if len(non_none) == 1:
                current = non_none[0]
                continue
            return current
        if isinstance(origin, type):
            return origin
        return current


def _classify_schema_target_uncached(schema_type: Any) -> "tuple[str, Any]":
    """Determine conversion target category and unwrapped type for ``schema_type``."""
    unwrapped = _unwrap_schema_type(schema_type)
    if is_typeddict(unwrapped):
        return ("msgspec", unwrapped)
    if isinstance(unwrapped, type):
        if sys.modules.get("msgspec") is not None and issubclass(unwrapped, aa_typing.Struct):
            return ("msgspec", unwrapped)
        if is_dataclass(unwrapped):
            return ("pydantic_dataclass" if _is_pydantic_dataclass(unwrapped) else "dataclass", unwrapped)
        if sys.modules.get("pydantic") is not None and issubclass(unwrapped, aa_typing.BaseModel):
            return ("pydantic", unwrapped)
        if is_attrs_schema(unwrapped):
            return ("attrs", unwrapped)
        return ("unsupported", cast("Any", unwrapped))
    origin = get_origin(unwrapped)
    if origin in _UNION_ORIGINS:
        non_none = [arg for arg in get_args(unwrapped) if arg is not _NONE_TYPE]
        if non_none and all(_classify_schema_target_uncached(arg)[0] in ("msgspec", "dataclass") for arg in non_none):
            return ("msgspec", unwrapped)
    return ("unsupported", unwrapped)


@lru_cache(maxsize=256)
def _classify_schema_target_cached(schema_type: Any) -> "tuple[str, Any]":
    """Cached wrapper around :func:`_classify_schema_target_uncached`."""
    return _classify_schema_target_uncached(schema_type)


def _get_schema_target(schema_type: Any) -> "tuple[str, Any]":
    """Return cached conversion category and unwrapped target, falling back for unhashable annotations."""
    try:
        return _classify_schema_target_cached(schema_type)
    except TypeError:
        return _classify_schema_target_uncached(schema_type)


def _allows_none(schema_type: Any) -> bool:
    """Return whether ``schema_type`` accepts ``None`` via ``Optional`` or ``Union``."""
    current = schema_type
    while True:
        origin = get_origin(current)
        if origin is Annotated:
            args = get_args(current)
            if args:
                current = args[0]
                continue
        if origin in _UNION_ORIGINS:
            return any(arg is _NONE_TYPE or _allows_none(arg) for arg in get_args(current))
        return current is _NONE_TYPE


def _extract_typeddict_keys(typeddict_type: Any) -> "tuple[str, ...]":
    """Return declared and inherited field names for a ``TypedDict`` class."""
    required_keys = getattr(typeddict_type, "__required_keys__", None)
    optional_keys = getattr(typeddict_type, "__optional_keys__", None)
    if required_keys is not None or optional_keys is not None:
        all_keys: set[str] = set()
        if required_keys:
            all_keys.update(required_keys)
        if optional_keys:
            all_keys.update(optional_keys)
        return tuple(sorted(all_keys))
    return tuple(getattr(typeddict_type, "__annotations__", ()))


def _collect_arm_field_names(arm: Any) -> "tuple[str, ...]":
    """Collect field names for a non-TypedDict union arm such as ``Struct`` or ``dataclass``."""
    unwrapped = _unwrap_schema_type(arm)
    if isinstance(unwrapped, type):
        if sys.modules.get("msgspec") is not None and issubclass(unwrapped, aa_typing.Struct):
            return tuple(getattr(unwrapped, "__struct_fields__", ()))
        if is_dataclass(unwrapped):
            return tuple(field.name for field in dataclass_fields(unwrapped))
    return ()


def _extract_typeddict_field_hints(typeddict_type: Any) -> "dict[str, Any]":
    """Return resolved field annotations for ``typeddict_type`` when available."""
    try:
        return get_type_hints(typeddict_type, include_extras=False)
    except (NameError, TypeError, AttributeError):
        raw = getattr(typeddict_type, "__annotations__", None)
        return dict(cast("Mapping[str, Any]", raw)) if isinstance(raw, Mapping) else {}


def _collect_nested_typeddict_spec(annotation: Any, seen: "frozenset[Any]") -> Any:
    """Return a normalization descriptor when ``annotation`` contains a nested ``TypedDict``."""
    direct = _collect_typeddict_conversion_plan(annotation, seen)
    if direct is not None:
        return ("item", direct)
    current = annotation
    while True:
        origin = get_origin(current)
        if origin is Annotated:
            args = get_args(current)
            if args:
                current = args[0]
                continue
        if origin in _UNION_ORIGINS:
            non_none = [arg for arg in get_args(current) if arg is not _NONE_TYPE]
            if len(non_none) == 1:
                current = non_none[0]
                continue
            return None
        break
    origin = get_origin(current)
    args = get_args(current)
    if not args:
        return None
    if origin in (list, tuple, set, frozenset) or (
        isinstance(origin, type) and issubclass(origin, Sequence) and origin not in (str, bytes, bytearray)
    ):
        inner_args = [arg for arg in args if arg is not Ellipsis]
        if len(inner_args) == 1:
            inner_spec = _collect_nested_typeddict_spec(inner_args[0], seen)
            if inner_spec is not None:
                return ("seq", inner_spec)
    elif origin is dict and len(args) == 2:  # noqa: PLR2004
        inner_spec = _collect_nested_typeddict_spec(args[1], seen)
        if inner_spec is not None:
            return ("map", inner_spec)
    return None


def _collect_union_typeddict_plan(
    union_type: Any,
    seen: "frozenset[Any]",
) -> "Optional[tuple[tuple[str, ...], tuple[type[Any], ...], dict[str, Any]]]":
    """Merge ``TypedDict`` conversion plans across all non-``None`` arms of a union."""
    names: list[str] = []
    preserve_types: list[type[Any]] = []
    nested_plans: dict[str, Any] = {}
    has_typeddict = False
    for arm in get_args(union_type):
        if arm is _NONE_TYPE:
            continue
        arm_plan = _collect_typeddict_conversion_plan(arm, seen)
        if arm_plan is not None:
            has_typeddict = True
            names.extend(name for name in arm_plan[0] if name not in names)
            preserve_types.extend(tp for tp in arm_plan[1] if tp not in preserve_types)
            for key, spec in arm_plan[2].items():
                nested_plans.setdefault(key, spec)
            continue
        arm_unwrapped = _unwrap_schema_type(arm)
        if isinstance(arm_unwrapped, type) and arm_unwrapped not in preserve_types:
            preserve_types.append(arm_unwrapped)
        names.extend(name for name in _collect_arm_field_names(arm) if name not in names)
    return (tuple(names), tuple(preserve_types), nested_plans) if has_typeddict else None


def _collect_typeddict_conversion_plan(
    schema_type: Any,
    seen: "frozenset[Any]" = frozenset(),
) -> "Optional[tuple[tuple[str, ...], tuple[type[Any], ...], dict[str, Any]]]":
    """Return field names, non-TypedDict classes, and nested field specs when ``schema_type`` includes a ``TypedDict``."""
    unwrapped = _unwrap_schema_type(schema_type)
    if is_typeddict(unwrapped):
        keys = _extract_typeddict_keys(unwrapped)
        if unwrapped in seen:
            return (keys, (), {})
        next_seen = seen | {unwrapped}
        nested = {
            name: spec
            for name, hint in _extract_typeddict_field_hints(unwrapped).items()
            if name in keys and (spec := _collect_nested_typeddict_spec(hint, next_seen)) is not None
        }
        return (keys, (), nested)
    if get_origin(unwrapped) in _UNION_ORIGINS:
        return _collect_union_typeddict_plan(unwrapped, seen)
    return None


def _normalize_nested_typeddict_value(value: Any, spec: "tuple[str, Any]") -> Any:
    """Recursively normalize nested ORM or mapping values for ``TypedDict`` conversion."""
    if value is None:
        return None
    kind, inner = spec
    if kind == "item":
        field_names, preserve_types, nested_plans = inner
        return _typeddict_item_to_dict(value, field_names, preserve_types, nested_plans)
    if kind == "seq" and isinstance(value, (list, tuple, set, frozenset)):
        items = cast("Sequence[Any]", value)
        return [_normalize_nested_typeddict_value(entry, inner) for entry in items]
    if kind == "map" and isinstance(value, Mapping):
        mapping = cast("Mapping[object, Any]", value)
        return {k: _normalize_nested_typeddict_value(v, inner) for k, v in mapping.items()}
    return value


def _typeddict_item_to_dict(
    item: Any,
    field_names: "tuple[str, ...]",
    preserve_types: "tuple[type[Any], ...]" = (),
    nested_plans: "Optional[dict[str, Any]]" = None,
) -> Any:
    """Coerce a mapping, row, or model instance into a ``dict`` for ``TypedDict`` conversion."""
    if item is None:
        return None
    if preserve_types and isinstance(item, preserve_types):
        return item
    if isinstance(item, dict):
        raw_dict = cast("dict[object, Any]", item)
        result: dict[object, Any] = (
            {k if type(k) is str else str(k) if isinstance(k, str) else k: v for k, v in raw_dict.items()}
            if any(type(k) is not str and isinstance(k, str) for k in raw_dict)
            else raw_dict
        )
    else:
        source: Any = getattr(item, "_mapping", item)
        if isinstance(source, Mapping):
            result = {
                k if type(k) is str else str(k) if isinstance(k, str) else k: v
                for k, v in cast("Mapping[object, Any]", source).items()
            }
        elif field_names:
            result = cast("dict[object, Any]", _read_field_values(item, field_names))
        else:
            result = cast("dict[object, Any]", schema_dump(item))
    if nested_plans:
        normalized = dict(result)
        for key, spec in nested_plans.items():
            if key in normalized and normalized[key] is not None:
                normalized[key] = _normalize_nested_typeddict_value(normalized[key], spec)
        return normalized
    return result


def _is_pydantic_dataclass(schema_type: "type[Any]") -> bool:
    """Return whether ``schema_type`` is a Pydantic dataclass, which Pydantic validates.

    Args:
        schema_type: Class to check.

    Returns:
        ``True`` for a class built with ``pydantic.dataclasses.dataclass``.
    """
    return is_dataclass(schema_type) and "__pydantic_validator__" in vars(schema_type)


@lru_cache(maxsize=128)
def _get_dataclass_init_field_names(schema_type: "type[Any]") -> "tuple[str, ...]":
    """Get and cache the names of the fields a dataclass accepts in ``__init__``.

    Args:
        schema_type: Dataclass to get field names for.

    Returns:
        Names of the dataclass fields declared with ``init=True``, in declaration order.
    """
    return tuple(field.name for field in dataclass_fields(schema_type) if field.init)


def _read_field_values(item: Any, field_names: "tuple[str, ...]") -> "dict[str, Any]":
    """Read the values of ``field_names`` from a model, row, row mapping or dict.

    Names the item does not provide are left out, so the target's defaults apply.

    Args:
        item: Item to read from.
        field_names: Names of the values to read.

    Returns:
        The values keyed by field name.
    """
    source: Any = getattr(item, "_mapping", item)
    if type(source) is dict or isinstance(source, Mapping):
        mapping = cast("Mapping[str, Any]", source)
        return {name: mapping[name] for name in field_names if name in mapping}
    values: dict[str, Any] = {}
    for name in field_names:
        value = getattr(item, name, _MISSING)
        if value is not _MISSING:
            values[name] = value
    return values


def _convert_to_dataclass(
    data: Any,
    schema_type: Any,
    dataclass_type: Any,
    filters: Any,
    total: "Optional[int]",
) -> Any:
    """Convert ``data`` to a dataclass that ``msgspec`` does not build.

    Pydantic dataclasses are validated by Pydantic. Other dataclasses receive the declared field values unchanged.

    Args:
        data: A single item or a sequence of items.
        schema_type: Target schema annotation (preserving ``Optional``, ``Annotated``, or generics).
        dataclass_type: Unwrapped target dataclass class.
        filters: Filters used to build the pagination container.
        total: Total row count for the pagination container.

    Returns:
        A ``schema_type`` instance, or an :class:`~advanced_alchemy.service.pagination.OffsetPagination` of them.
    """
    field_names = _get_dataclass_init_field_names(dataclass_type)
    validated = _is_pydantic_dataclass(dataclass_type)
    allows_none = _allows_none(schema_type)
    if not _is_sequence_data(data):
        if data is None and allows_none:
            return None
        values = _read_field_values(data, field_names)
        return (
            get_type_adapter(schema_type).validate_python(values, from_attributes=True)
            if validated
            else dataclass_type(**values)
        )
    rows = cast("Sequence[Any]", data)
    items: Any
    if validated:
        items = get_type_adapter(_get_list_schema_type(schema_type)).validate_python(
            [None if (allows_none and row is None) else _read_field_values(row, field_names) for row in rows],
            from_attributes=True,
        )
    else:
        items = [
            None if (allows_none and row is None) else dataclass_type(**_read_field_values(row, field_names))
            for row in rows
        ]
    return _create_pagination(items, filters, total)


def _create_pagination(items: Any, filters: Any, total: "Optional[int]") -> "OffsetPagination[Any]":
    """Create OffsetPagination with consistent limit_offset logic.

    Args:
        items: Items to paginate.
        filters: Filters to extract LimitOffsetFilter from.
        total: Total count or None.

    Returns:
        OffsetPagination instance.
    """
    limit_offset = find_filter(LimitOffsetFilter, filters=filters) if filters else None
    item_count = len(items)
    if limit_offset is None:
        return OffsetPagination(
            items=items,
            limit=item_count,
            offset=0,
            total=total if total is not None else item_count,
        )
    return OffsetPagination(
        items=items,
        limit=limit_offset.limit,
        offset=limit_offset.offset,
        total=total if total is not None else item_count,
    )

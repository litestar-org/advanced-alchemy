import logging
from collections.abc import Callable, Collection, Generator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass, field, replace
from functools import cached_property, singledispatchmethod
from inspect import Signature, signature
from typing import (
    Any,
    ClassVar,
    Generic,
    Literal,
    Optional,
    Union,
    get_args,
    get_origin,
)

from litestar.dto.base_dto import AbstractDTO
from litestar.dto.config import DTOConfig
from litestar.dto.data_structures import DTOFieldDefinition
from litestar.dto.field import DTO_FIELD_META_KEY, DTOField, Mark, extract_dto_field
from litestar.types.empty import Empty
from litestar.typing import FieldDefinition
from litestar.utils.signature import ParsedSignature, get_fn_type_hints
from sqlalchemy import Column, inspect, orm, sql
from sqlalchemy.ext.associationproxy import AssociationProxy, AssociationProxyExtensionType
from sqlalchemy.ext.hybrid import HybridExtensionType, hybrid_property
from sqlalchemy.orm import (
    ColumnProperty,
    CompositeProperty,
    DeclarativeBase,
    DynamicMapped,
    InspectionAttr,
    InstrumentedAttribute,
    Mapped,
    MappedColumn,
    NotExtension,
    QueryableAttribute,
    Relationship,
    RelationshipDirection,
    RelationshipProperty,
    WriteOnlyMapped,
)
from sqlalchemy.sql.expression import ColumnClause, Label
from sqlalchemy.types import UserDefinedType
from typing_extensions import TypeAlias, TypeVar

from advanced_alchemy.exceptions import ImproperConfigurationError

__all__ = ("SQLAlchemyDTO", "SQLAlchemyDTOConfig")

logger = logging.getLogger(__name__)

T = TypeVar("T", bound="Union[DeclarativeBase, Collection[DeclarativeBase]]")

ElementType: TypeAlias = Union[
    "Column[Any]", "RelationshipProperty[Any]", "CompositeProperty[Any]", "ColumnClause[Any]", "Label[Any]"
]

SQLA_NS = {**vars(orm), **vars(sql)}


@dataclass(frozen=True)
class SQLAlchemyDTOConfig(DTOConfig):
    """Additional controls for the generated SQLAlchemy DTO."""

    exclude: AbstractSet[Union[str, InstrumentedAttribute[Any]]] = field(default_factory=set)  # type: ignore[assignment] # pyright: ignore[reportIncompatibleVariableOverride]
    """Explicitly exclude fields from the generated DTO.

    If exclude is specified, all fields not specified in exclude will be included by default.

    Notes:
        - The field names are dot-separated paths to nested fields, e.g. ``"address.street"`` will
            exclude the ``"street"`` field from a nested ``"address"`` model.
        - 'exclude' mutually exclusive with 'include' - specifying both values will raise an
            ``ImproperlyConfiguredException``.
    """
    include: AbstractSet[Union[str, InstrumentedAttribute[Any]]] = field(default_factory=set)  # type: ignore[assignment] # pyright: ignore[reportIncompatibleVariableOverride]
    """Explicitly include fields in the generated DTO.

    If include is specified, all fields not specified in include will be excluded by default.

    Notes:
        - The field names are dot-separated paths to nested fields, e.g. ``"address.street"`` will
            include the ``"street"`` field from a nested ``"address"`` model.
        - 'include' mutually exclusive with 'exclude' - specifying both values will raise an
            ``ImproperlyConfiguredException``.
    """
    rename_fields: dict[Union[str, InstrumentedAttribute[Any]], str] = field(default_factory=dict)  # type: ignore[assignment] # pyright: ignore[reportIncompatibleVariableOverride]
    """Mapping of field names, to new name."""

    include_implicit_fields: Union[bool, Literal["hybrid-only"]] = True
    """Fields that are implicitly mapped are included.

    Turning this off will lead to exclude all fields not using ``Mapped`` annotation,

    When setting this to ``hybrid-only``, all implicitly mapped fields are excluded
    with the exception for hybrid properties.
    """

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(
            self, "exclude", {f.key if isinstance(f, InstrumentedAttribute) else f for f in self.exclude}
        )
        object.__setattr__(
            self, "include", {f.key if isinstance(f, InstrumentedAttribute) else f for f in self.include}
        )
        object.__setattr__(
            self,
            "rename_fields",
            {f.key if isinstance(f, InstrumentedAttribute) else f: v for f, v in self.rename_fields.items()},
        )


class SQLAlchemyDTO(AbstractDTO[T], Generic[T]):
    """Support for domain modelling with SQLAlchemy."""

    config: ClassVar[SQLAlchemyDTOConfig]

    @staticmethod
    def _ensure_sqla_dto_config(config: Union[DTOConfig, SQLAlchemyDTOConfig]) -> SQLAlchemyDTOConfig:
        if not isinstance(config, SQLAlchemyDTOConfig):
            return SQLAlchemyDTOConfig(**asdict(config))

        return config

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if hasattr(cls, "config"):
            cls.config = cls._ensure_sqla_dto_config(cls.config)  # pyright: ignore[reportIncompatibleVariableOverride]

    @singledispatchmethod
    @classmethod
    def handle_orm_descriptor(
        cls,
        extension_type: Union[NotExtension, AssociationProxyExtensionType, HybridExtensionType],
        orm_descriptor: InspectionAttr,
        key: str,
        model_type_hints: dict[str, FieldDefinition],
        model_name: str,
    ) -> list[DTOFieldDefinition]:
        msg = f"Unsupported extension type: {extension_type}"
        raise NotImplementedError(msg)

    @handle_orm_descriptor.register(NotExtension)
    @classmethod
    def _(
        cls,
        extension_type: NotExtension,
        key: str,
        orm_descriptor: InspectionAttr,
        model_type_hints: dict[str, FieldDefinition],
        model_name: str,
    ) -> list[DTOFieldDefinition]:
        if not isinstance(orm_descriptor, QueryableAttribute):  # pragma: no cover
            msg = f"Unexpected descriptor type for '{extension_type}': '{orm_descriptor}'"
            raise NotImplementedError(msg)

        elem: ElementType
        if isinstance(
            orm_descriptor.property,  # pyright: ignore[reportUnknownMemberType]
            ColumnProperty,  # pragma: no cover
        ):
            if not isinstance(
                orm_descriptor.property.expression,  # pyright: ignore[reportUnknownMemberType]
                (Column, ColumnClause, Label),
            ):
                msg = f"Expected 'Column', got: '{orm_descriptor.property.expression}, {type(orm_descriptor.property.expression)}'"  # pyright: ignore[reportUnknownMemberType]
                raise NotImplementedError(msg)
            elem = orm_descriptor.property.expression  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
        elif isinstance(orm_descriptor.property, (RelationshipProperty, CompositeProperty)):  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
            elem = orm_descriptor.property  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
        else:  # pragma: no cover
            msg = f"Unhandled property type: '{orm_descriptor.property}'"  # pyright: ignore[reportUnknownMemberType]
            raise NotImplementedError(msg)

        default, default_factory = _detect_defaults(elem)  # pyright: ignore

        try:
            if (field_definition := model_type_hints[key]).origin in {
                Mapped,
                WriteOnlyMapped,
                DynamicMapped,
                Relationship,
            }:
                (field_definition,) = field_definition.inner_types
            else:  # pragma: no cover
                msg = f"Expected 'Mapped' origin, got: '{field_definition.origin}'"
                raise NotImplementedError(msg)
        except KeyError:
            field_definition = parse_type_from_element(elem, orm_descriptor)  # pyright: ignore

        field_info: Mapping[str, Any] = getattr(elem, "info", None) or {}  # pyright: ignore[reportUnknownArgumentType]
        if field_info.get(DTO_FIELD_META_KEY) is None and isinstance(orm_descriptor, InstrumentedAttribute):
            field_info = orm_descriptor.info
        dto_field = cls._extract_dto_field(field_definition, field_info)

        return [
            DTOFieldDefinition.from_field_definition(
                field_definition=replace(
                    field_definition,
                    name=key,
                    default=default,
                ),
                default_factory=default_factory,
                dto_field=dto_field,
                model_name=model_name,
            ),
        ]

    @handle_orm_descriptor.register(AssociationProxyExtensionType)
    @classmethod
    def _(
        cls,
        extension_type: AssociationProxyExtensionType,
        key: str,
        orm_descriptor: InspectionAttr,
        model_type_hints: dict[str, FieldDefinition],
        model_name: str,
    ) -> list[DTOFieldDefinition]:
        if not isinstance(orm_descriptor, AssociationProxy):  # pragma: no cover
            msg = f"Unexpected descriptor type '{orm_descriptor}' for '{extension_type}'"
            raise NotImplementedError(msg)

        if (field_definition := model_type_hints[key]).origin is AssociationProxy:
            (field_definition,) = field_definition.inner_types
        else:  # pragma: no cover
            msg = f"Expected 'AssociationProxy' origin, got: '{field_definition.origin}'"
            raise NotImplementedError(msg)

        return [
            DTOFieldDefinition.from_field_definition(
                field_definition=replace(
                    field_definition,
                    name=key,
                    default=Empty,
                ),
                default_factory=None,
                dto_field=cls._extract_dto_field(
                    field_definition,
                    orm_descriptor.info,
                    default_mark=Mark.READ_ONLY,
                ),
                model_name=model_name,
            ),
        ]

    @handle_orm_descriptor.register(HybridExtensionType)
    @classmethod
    def _(
        cls,
        extension_type: HybridExtensionType,
        key: str,
        orm_descriptor: InspectionAttr,
        model_type_hints: dict[str, FieldDefinition],
        model_name: str,
    ) -> list[DTOFieldDefinition]:
        if not isinstance(orm_descriptor, hybrid_property):
            msg = f"Unexpected descriptor type '{orm_descriptor}' for '{extension_type}'"
            raise NotImplementedError(msg)

        getter_return_type = cls._parse_getter_return_type(orm_descriptor.fget, {})  # pyright: ignore[reportUnknownArgumentType,reportUnknownMemberType,reportAttributeAccessIssue]

        field_defs = [
            DTOFieldDefinition.from_field_definition(
                field_definition=replace(
                    getter_return_type,
                    name=orm_descriptor.__name__,
                    default=Empty,
                ),
                default_factory=None,
                dto_field=cls._extract_dto_field(
                    getter_return_type,
                    orm_descriptor.info,
                    default_mark=Mark.READ_ONLY,
                ),
                model_name=model_name,
            ),
        ]

        if orm_descriptor.fset is not None:  # pyright: ignore[reportUnknownMemberType]
            setter_param = cls._parse_setter_param(orm_descriptor.fset, {})  # pyright: ignore[reportUnknownArgumentType,reportUnknownMemberType]
            field_defs.append(
                DTOFieldDefinition.from_field_definition(
                    field_definition=replace(
                        setter_param,
                        name=orm_descriptor.__name__,
                        default=Empty,
                    ),
                    default_factory=None,
                    dto_field=cls._extract_dto_field(
                        setter_param,
                        orm_descriptor.info,
                        default_mark=Mark.WRITE_ONLY,
                    ),
                    model_name=model_name,
                ),
            )

        return field_defs

    @classmethod
    def _get_property_fields(
        cls,
        model_type: "type[DeclarativeBase]",
        processed_fields: set[str],
        namespace: Optional[dict[str, Any]] = None,
    ) -> "dict[str, FieldDefinition]":
        """Get fields defined as @property or @cached_property on the model.

        Properties are marked read-only; setter support is not implemented.
        Walks ``model_type.__mro__`` dictionaries directly rather than invoking
        ``getattr`` or ``inspect.getmembers`` so descriptors are not evaluated.

        Args:
            model_type: The SQLAlchemy model type to extract properties from.
            processed_fields: Fields to exclude
            namespace: Optional pre-populated forward-reference resolution namespace.

        Returns:
            A dictionary mapping property names to their field definitions.
        """
        resolved_namespace = namespace if namespace is not None else cls.get_model_namespace(model_type)
        sqla_internal_properties = {"awaitable_attrs", "registry", "metadata"}
        exclude = {*processed_fields, *sqla_internal_properties}

        properties: dict[str, FieldDefinition] = {}

        for base in model_type.__mro__:
            for name, member in base.__dict__.items():
                if name in exclude:
                    continue
                exclude.add(name)

                if isinstance(member, cached_property):
                    func = member.func
                elif isinstance(member, property):
                    if member.fget is None:
                        continue
                    func = member.fget
                else:
                    continue

                try:
                    properties[name] = replace(cls._parse_getter_return_type(func, resolved_namespace), name=name)
                except (AttributeError, TypeError, ValueError) as e:
                    logger.debug(
                        "could not parse type hint for property %s.%s: %s, using Any type",
                        model_type.__name__,
                        name,
                        e,
                    )
                    properties[name] = FieldDefinition.from_annotation(Any, name=name)

        return properties

    @classmethod
    def generate_field_definitions(cls, model_type: type[DeclarativeBase]) -> Generator[DTOFieldDefinition, None, None]:
        """Generate DTO field definitions from a SQLAlchemy model.

        Duplicates of hybrid property descriptors across bound method names are deduplicated,
        and unreflectable descriptors excluded or omitted by ``SQLAlchemyDTOConfig`` on the
        root model are skipped prior to transfer-type resolution while preserving path-scoped
        nested filtering.

        Args:
            model_type: The SQLAlchemy model type to generate field definitions from.

        Yields:
            A generator yielding DTO field definitions.

        Raises:
            RuntimeError: If the mapper cannot be found for the model type.
        """
        if (mapper := inspect(model_type)) is None:  # pragma: no cover # pyright: ignore[reportUnnecessaryComparison]
            msg = "Unexpected `None` value for mapper."  # type: ignore[unreachable]
            raise RuntimeError(msg)

        namespace = {**SQLA_NS, **{m.class_.__name__: m.class_ for m in mapper.registry.mappers if m is not mapper}}
        model_type_hints = cls.get_model_type_hints(model_type, namespace=namespace)
        model_name = model_type.__name__
        include_implicit_fields = cls.config.include_implicit_fields
        root_model = getattr(cls, "model_type", model_type)
        if get_origin(root_model) is not None:
            type_args = get_args(root_model)
            if len(type_args) == 1:
                root_model = type_args[0]
        is_root_model = root_model is model_type
        excluded_keys: set[str] = {k for k in cls.config.exclude if isinstance(k, str)} if is_root_model else set()
        included_keys: set[str] = (
            {k.split(".", 1)[0] for k in cls.config.include if isinstance(k, str)}
            if is_root_model and cls.config.include
            else set()
        )

        seen_hybrid_descriptors: set[Any] = set()
        skipped_descriptors = cls._collect_composite_keys(mapper)
        processed_fields: set[str] = set(skipped_descriptors)
        yielded_sqla_keys: set[str] = set()

        for key, orm_descriptor in mapper.all_orm_descriptors.items():
            processed_fields.add(key)
            if key in skipped_descriptors:
                continue

            definitions = cls._resolve_descriptor_definitions(
                model_type=model_type,
                key=key,
                orm_descriptor=orm_descriptor,
                model_type_hints=model_type_hints,
                model_name=model_name,
                seen_hybrid_descriptors=seen_hybrid_descriptors,
                include_implicit_fields=include_implicit_fields,
                is_filtered_out=cls._is_filtered_out(key, excluded_keys, included_keys),
            )
            for definition in definitions:
                yielded_sqla_keys.add(definition.name)
                yield definition

        property_fields = cls._get_property_fields(model_type, processed_fields, namespace=namespace)
        for key, property_field_definition in property_fields.items():
            if key.startswith("_") or key in yielded_sqla_keys:
                continue
            if (
                cls._is_filtered_out(key, excluded_keys, included_keys)
                and property_field_definition.annotation is Empty
            ):
                continue

            yield DTOFieldDefinition.from_field_definition(
                field_definition=replace(
                    property_field_definition,
                    name=key,
                    default=Empty,
                ),
                model_name=model_name,
                default_factory=None,
                dto_field=cls._extract_dto_field(
                    property_field_definition,
                    {},
                    default_mark=Mark.READ_ONLY,
                ),
            )

    @classmethod
    def detect_nested_field(cls, field_definition: FieldDefinition) -> bool:
        return field_definition.is_subclass_of(DeclarativeBase)

    @staticmethod
    def _is_filtered_out(key: str, excluded_keys: set[str], included_keys: set[str]) -> bool:
        """Return whether ``key`` is excluded or omitted from root ``include`` keys."""
        return key in excluded_keys or bool(included_keys and key not in included_keys)

    @staticmethod
    def _collect_composite_keys(mapper: Any) -> set[str]:
        """Collect underlying column keys owned by composite properties on ``mapper``."""
        skipped: set[str] = set()
        for composite_property in mapper.composites:  # pragma: no cover
            for attr in composite_property.attrs:
                if isinstance(attr, (MappedColumn, Column)):
                    skipped.add(attr.name)
                elif isinstance(attr, str):
                    skipped.add(attr)
        return skipped

    @staticmethod
    def _should_skip_implicit_descriptor(
        key: str,
        orm_descriptor: Any,
        *,
        is_hybrid_property: bool,
        include_implicit_fields: Union[bool, Literal["hybrid-only"]],
        model_type_hints: dict[str, Any],
    ) -> bool:
        """Return whether an unannotated ORM descriptor is skipped under ``include_implicit_fields``."""
        dto_field: Optional[DTOField] = None
        if hasattr(orm_descriptor, "property"):
            prop = getattr(orm_descriptor, "property", None)
            if prop and hasattr(prop, "info"):
                dto_field = prop.info.get(DTO_FIELD_META_KEY)
            elif hasattr(orm_descriptor, "info"):
                dto_field = orm_descriptor.info.get(DTO_FIELD_META_KEY)

        is_field_marked_not_private = bool(dto_field and dto_field.mark is not Mark.PRIVATE)
        should_exclude_anything_implicit = not include_implicit_fields and key not in model_type_hints
        should_exclude_non_hybrid_only = (
            not is_hybrid_property and include_implicit_fields == "hybrid-only" and key not in model_type_hints
        )
        return not is_field_marked_not_private and (should_exclude_anything_implicit or should_exclude_non_hybrid_only)

    @classmethod
    def _resolve_descriptor_definitions(
        cls,
        *,
        model_type: type[DeclarativeBase],
        key: str,
        orm_descriptor: InspectionAttr,
        model_type_hints: dict[str, FieldDefinition],
        model_name: str,
        seen_hybrid_descriptors: set[Any],
        include_implicit_fields: Union[bool, Literal["hybrid-only"]],
        is_filtered_out: bool,
    ) -> list[DTOFieldDefinition]:
        """Resolve DTO field definitions for one ORM descriptor, skipping unreflectable filtered-out entries."""
        prop_obj: object = getattr(orm_descriptor, "property", None)
        rel_mapper: Any = getattr(prop_obj, "mapper", None)
        if is_filtered_out and (
            (isinstance(orm_descriptor, AssociationProxy) and key not in model_type_hints)
            or (isinstance(prop_obj, RelationshipProperty) and getattr(rel_mapper, "class_", None) is not model_type)
        ):
            return []

        if is_hybrid_property := isinstance(orm_descriptor, hybrid_property):
            if orm_descriptor in seen_hybrid_descriptors:
                return []
            seen_hybrid_descriptors.add(orm_descriptor)  # pyright: ignore[reportUnknownMemberType]

        if cls._should_skip_implicit_descriptor(
            key,
            orm_descriptor,
            is_hybrid_property=is_hybrid_property,
            include_implicit_fields=include_implicit_fields,
            model_type_hints=model_type_hints,
        ):
            return []

        try:
            definitions = cls.handle_orm_descriptor(
                orm_descriptor.extension_type,
                key,
                orm_descriptor,
                model_type_hints,
                model_name,
            )
        except (NotImplementedError, ImproperConfigurationError):
            if is_filtered_out:
                return []
            raise

        return [d for d in definitions if not (is_filtered_out and d.annotation is Empty)]

    @staticmethod
    def _extract_dto_field(
        field_definition: FieldDefinition,
        field_info: Mapping[str, Any],
        *,
        default_mark: Optional[Mark] = None,
    ) -> DTOField:
        """Extract a ``DTOField`` from SQLAlchemy ``info`` or ``Annotated`` metadata.

        Values in ``field_info`` take precedence over ``Annotated`` metadata. When an
        annotated ``DTOField`` leaves ``mark`` unset, ``default_mark`` is preserved.
        """
        if field_info.get(DTO_FIELD_META_KEY) is not None:
            return extract_dto_field(field_definition, field_info)
        annotated = next((m for m in field_definition.metadata if isinstance(m, DTOField)), None)
        if annotated is None:
            return DTOField(mark=default_mark)
        if annotated.mark is None and default_mark is not None:
            return replace(annotated, mark=default_mark)
        return annotated

    @staticmethod
    def _parse_getter_return_type(func: Callable[..., Any], namespace: dict[str, Any]) -> FieldDefinition:
        """Parse a getter return type without requiring a typed ``self`` parameter."""
        return ParsedSignature.from_signature(Signature(), get_fn_type_hints(func, namespace=namespace)).return_type

    @staticmethod
    def _parse_setter_param(func: Callable[..., Any], namespace: dict[str, Any]) -> FieldDefinition:
        """Parse a hybrid property setter value parameter without requiring a typed ``self`` parameter."""
        func_signature = signature(func)
        value_signature = func_signature.replace(parameters=tuple(func_signature.parameters.values())[1:])
        parsed = ParsedSignature.from_signature(value_signature, get_fn_type_hints(func, namespace=namespace))
        return next(iter(parsed.parameters.values()))


def _detect_defaults(elem: ElementType) -> tuple[Any, Any]:
    """Detect client-inferable default and default factory values for a mapped SQLAlchemy attribute.

    Sequence, sentinel, and SQL clause-element defaults (such as ``func.now()`` or ``null()``)
    are evaluated database-side and leave the client DTO default as ``Empty``.
    """
    default: Any = Empty
    default_factory: Any = None  # pyright:ignore
    if sqla_default := getattr(elem, "default", None):
        if sqla_default.is_scalar:
            default = sqla_default.arg
        elif sqla_default.is_callable:

            def default_factory(d: Any = sqla_default) -> Any:
                return d.arg({})

        elif sqla_default.is_sequence or sqla_default.is_sentinel or sqla_default.is_clause_element:
            pass
        else:
            msg = "Unexpected default type"
            raise ValueError(msg)
    elif (isinstance(elem, RelationshipProperty) and detect_nullable_relationship(elem)) or getattr(
        elem, "nullable", False
    ):
        default = None

    return default, default_factory


def parse_type_from_element(elem: ElementType, orm_descriptor: InspectionAttr) -> FieldDefinition:  # noqa: PLR0911
    """Parses a type from a SQLAlchemy element.

    Args:
        elem: The SQLAlchemy element to parse.
        orm_descriptor: The attribute `elem` was extracted from.

    Raises:
        ImproperConfigurationError: If the type cannot be parsed.

    Returns:
        FieldDefinition: The parsed type.
    """

    if isinstance(elem, Column):
        if isinstance(elem.type, UserDefinedType) and elem.type.python_type is object:
            msg = f"Column type {elem.type!r} does not define a specific python_type"
            raise NotImplementedError(msg)
        if elem.nullable:
            return FieldDefinition.from_annotation(Optional[elem.type.python_type])
        return FieldDefinition.from_annotation(elem.type.python_type)

    if isinstance(elem, RelationshipProperty):
        if (
            elem.direction in {RelationshipDirection.ONETOMANY, RelationshipDirection.MANYTOMANY}
            and elem.uselist is not False
        ):
            collection_type = FieldDefinition.from_annotation(elem.collection_class or list)  # pyright: ignore[reportUnknownMemberType]
            return FieldDefinition.from_annotation(collection_type.safe_generic_origin[elem.mapper.class_])

        if detect_nullable_relationship(elem):
            return FieldDefinition.from_annotation(Optional[elem.mapper.class_])

        return FieldDefinition.from_annotation(elem.mapper.class_)

    if isinstance(elem, CompositeProperty):
        return FieldDefinition.from_annotation(elem.composite_class)

    if isinstance(orm_descriptor, InstrumentedAttribute):
        return FieldDefinition.from_annotation(orm_descriptor.type.python_type)

    msg = f"Unable to parse type from element '{elem}'. Consider adding a type hint."
    raise ImproperConfigurationError(msg)


def detect_nullable_relationship(elem: RelationshipProperty[Any]) -> bool:
    """Detects if a relationship is nullable.

    For MANYTOONE relationships (FK on this side), checks if all FK columns are nullable.
    For ONETOMANY with uselist=False (inverse side of one-to-one), the related object may not
    exist since no local FK enforces it, so these are always treated as nullable.

    Args:
        elem: The relationship to check.

    Returns:
        bool: ``True`` if the relationship is nullable, ``False`` otherwise.
    """
    if elem.direction == RelationshipDirection.MANYTOONE:
        return all(c.nullable for c in elem.local_columns)
    return elem.direction == RelationshipDirection.ONETOMANY and elem.uselist is False

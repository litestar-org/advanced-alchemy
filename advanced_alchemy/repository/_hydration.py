"""Model dictionary hydration and transient backref detachment utilities."""

import dataclasses
import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Optional, cast
from weakref import ReferenceType, WeakKeyDictionary, ref

from sqlalchemy import inspect
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.orm import Mapper, RelationshipProperty, class_mapper, object_session
from sqlalchemy.orm.decl_base import _declarative_constructor  # pyright: ignore[reportPrivateUsage]
from sqlalchemy.util import duck_type_collection

from advanced_alchemy.repository._upsert import was_attribute_set
from advanced_alchemy.repository.typing import ModelT
from advanced_alchemy.utils.serialization import is_msgspec_struct, schema_dump

__all__ = (
    "_convert_relationship_value",
    "allows_explicit_none_update",
    "mark_explicit_none_update",
    "model_from_dict",
    "partial_model_from_dict",
    "snapshot_and_detach_relationships",
    "supports_partial_hydration",
)

_EXPLICIT_NONE_UPDATE_KEY = "_aa_explicit_none_update"


def model_from_dict(model: type[ModelT], /, **kwargs: Any) -> ModelT:
    """Create an ORM model instance from a dictionary of attributes.

    This function recursively converts nested dictionaries into their
    corresponding SQLAlchemy model instances for relationship attributes.

    Args:
        model: The SQLAlchemy model class to instantiate.
        **kwargs: Keyword arguments containing model attribute values.
            For relationship attributes, values can be:
            - None: Sets the relationship to None
            - dict: Recursively converted to the related model instance
            - list[dict]: Each dict converted to related model instances
            - Model instance: Passed through unchanged

    Returns:
        ModelT: A new instance of the model populated with the provided values.
    """
    return _hydrate_model_dict(model, kwargs, partial=False)


def partial_model_from_dict(model: type[ModelT], /, **kwargs: Any) -> ModelT:
    """Create a partial ORM model instance without invoking ``model.__init__``.

    Used for partial updates so omitted attributes remain uninitialized across
    standard declarative models, ``MappedAsDataclass`` models (including models
    with required non-default fields), and ``SQLModel`` table models.

    Args:
        model: The SQLAlchemy model class to instantiate.
        **kwargs: Keyword arguments containing only the attributes to update.

    Returns:
        ModelT: A transient model instance with only ``kwargs`` populated.
    """
    return _hydrate_model_dict(model, kwargs, partial=True)


def supports_partial_hydration(model: type[Any]) -> bool:
    """Return whether ``model`` can be hydrated for partial updates without calling ``__init__``.

    Models using the default declarative constructor produce identical results either way, and
    ``MappedAsDataclass`` and ``SQLModel`` table models require partial hydration so omitted fields
    are not filled with constructor defaults. Models that define their own ``__init__`` keep calling
    it so derived attributes computed in the constructor are still applied on update.

    Args:
        model: The SQLAlchemy model class to inspect.

    Returns:
        bool: True if partial hydration preserves the model's constructor behavior.
    """
    original_init = class_mapper(model).class_manager.original_init
    if original_init is _declarative_constructor:
        return True
    if getattr(original_init, "__module__", "").startswith("sqlmodel"):
        return True
    init_code = getattr(original_init, "__code__", None)
    return dataclasses.is_dataclass(model) and getattr(init_code, "co_filename", None) == "<string>"


def mark_explicit_none_update(instance: Any) -> None:
    """Mark a transient update model so explicit ``None`` values write to columns with defaults."""
    try:
        state = inspect(instance, raiseerr=False)
    except (NoInspectionAvailable, TypeError, ValueError):
        return
    if state is not None and hasattr(state, "info"):
        state.info[_EXPLICIT_NONE_UPDATE_KEY] = True


def allows_explicit_none_update(state: Any) -> bool:
    """Return whether ``state`` was marked by ``Service.update(..., item_id=...)`` to write explicit ``None``."""
    info: Any = getattr(state, "info", None)
    if not isinstance(info, Mapping):
        return False
    return bool(cast("Mapping[str, Any]", info).get(_EXPLICIT_NONE_UPDATE_KEY))


def snapshot_and_detach_relationships(instance: Any, mapper: Any) -> dict[str, Any]:
    """Capture explicitly-set relationship values on ``instance`` and undo backref side effects.

    A common ``to_model_on_update`` pattern builds a transient instance and assigns
    already-persistent related objects (or a collection of them) to one of its
    relationships, purely so the caller can copy that value onto the real,
    session-attached instance afterwards. Because ``back_populates``/``backref``
    synchronization is a Python-side event that fires regardless of session state,
    the transient instance still gets appended into the related object's own
    collection - even though it is never added to the session. The next autoflush
    then tries to write that pairing, fails because the transient side has no
    identity, and emits ``SAWarning: ... not in session ...`` for it.

    This snapshots each explicitly-set relationship value before removing
    ``instance`` from the corresponding back-populated collection/attribute on
    every already-persistent related object, so the stale pairing never reaches a
    flush. Only relationships declared with ``back_populates`` on a transient
    ``instance`` are touched; persistent instances and one-directional
    relationships are left untouched.

    Args:
        instance: The (possibly transient) instance to inspect.
        mapper: The SQLAlchemy instance-state/mapper for ``instance``.

    Returns:
        A mapping of relationship name to the value that was explicitly set on
        ``instance``, captured before any backref cleanup.
    """
    values: dict[str, Any] = {}
    is_transient = object_session(instance) is None
    for relationship in mapper.mapper.relationships:
        if not was_attribute_set(instance, mapper, relationship.key):
            continue
        raw_value: Any = instance.__dict__.get(relationship.key)
        snapshotted, related_items = _snapshot_relationship_items(raw_value)
        values[relationship.key] = snapshotted

        back_attr = relationship.back_populates
        if is_transient and back_attr and raw_value is not None:
            _detach_transient_backrefs(instance, related_items, back_attr)
    return values


class _ModelHydrationSpec:
    """Cached mapper metadata for model dictionary hydration."""

    __slots__ = ("attr_names", "relationships")

    def __init__(self, model: type[Any], *, mapper: Optional[Mapper[Any]] = None) -> None:
        resolved_mapper: Mapper[Any] = class_mapper(model) if mapper is None else mapper
        self.attr_names = frozenset(resolved_mapper.attrs.keys())
        self.relationships: dict[str, tuple[ReferenceType[type[Any]], bool, type[Any]]] = {
            key: (ref(attr.mapper.class_), bool(attr.uselist), self._resolve_relationship_kind(model, key, attr))
            for key, attr in resolved_mapper.attrs.items()
            if isinstance(attr, RelationshipProperty)
        }

    @staticmethod
    def _resolve_relationship_kind(model: type[Any], key: str, attr: RelationshipProperty[Any]) -> type[Any]:
        if not attr.uselist:
            return list
        impl = getattr(model, key).impl
        collection_factory = getattr(impl, "collection_factory", None)
        if collection_factory is None:
            return _collection_kind(attr.collection_class)  # pyright: ignore[reportUnknownMemberType]
        try:
            return duck_type_collection(collection_factory()) or list
        except TypeError:
            return _collection_kind(attr.collection_class)  # pyright: ignore[reportUnknownMemberType]


_HYDRATION_SPEC_CACHE: "WeakKeyDictionary[type[Any], tuple[tuple[int, int], _ModelHydrationSpec]]" = WeakKeyDictionary()
_HYDRATION_SPEC_LOCK = threading.Lock()


def _get_hydration_spec(model: type[Any]) -> _ModelHydrationSpec:
    mapper = class_mapper(model)
    signature = (len(mapper.columns), len(mapper.relationships))
    cached = _HYDRATION_SPEC_CACHE.get(model)
    if cached is not None and cached[0] == signature:
        return cached[1]
    with _HYDRATION_SPEC_LOCK:
        cached = _HYDRATION_SPEC_CACHE.get(model)
        if cached is not None and cached[0] == signature:
            return cached[1]
        spec = _ModelHydrationSpec(model, mapper=mapper)
        _HYDRATION_SPEC_CACHE[model] = (signature, spec)
        return spec


def _hydrate_model_dict(model: type[ModelT], kwargs: Mapping[str, Any], *, partial: bool = False) -> ModelT:
    spec = _get_hydration_spec(model)

    attr_names = spec.attr_names
    relationships = spec.relationships
    if not relationships:
        converted_data: dict[str, Any] = {key: value for key, value in kwargs.items() if key in attr_names}
    else:
        converted_data = {}
        for key, value in kwargs.items():
            if key not in attr_names:
                continue
            rel = relationships.get(key)
            if rel is not None:
                related_model_ref, is_collection, collection_kind = rel
                related_model = related_model_ref()
                if related_model is None:
                    related_model = class_mapper(model).relationships[key].mapper.class_
                converted_data[key] = _convert_relationship_value(
                    value=value,
                    related_model=related_model,
                    is_collection=is_collection,
                    collection_kind=collection_kind,
                )
            else:
                converted_data[key] = value

    if partial:
        instance = class_mapper(model).class_manager.new_instance()
        for key, value in converted_data.items():
            setattr(instance, key, value)
        return instance

    return model(**converted_data)


def _snapshot_relationship_items(raw_value: Any) -> tuple[Any, list[Any]]:
    if isinstance(raw_value, Mapping):
        mapping = cast("dict[Any, Any]", raw_value)
        return dict(mapping), list(mapping.values())
    if isinstance(raw_value, (list, set)):
        items = cast("Iterable[Any]", raw_value)
        return (set(items) if isinstance(raw_value, set) else list(items)), list(items)
    return raw_value, [raw_value]


def _detach_transient_backrefs(instance: Any, related_items: Sequence[Any], back_attr: str) -> None:
    for related in related_items:
        related_state: Any = inspect(related, raiseerr=False)  # pyright: ignore[reportUnknownVariableType]
        if related is None or related_state is None:
            continue
        back_value: Any = related.__dict__.get(back_attr)
        if isinstance(back_value, (list, set)) and instance in back_value:
            cast("Any", back_value).remove(instance)
        elif isinstance(back_value, Mapping):
            mapped_back = cast("dict[Any, Any]", back_value)
            for key in [key for key, value in mapped_back.items() if value is instance]:
                del mapped_back[key]
        elif back_value is instance:
            setattr(related, back_attr, None)
        else:
            pending: Any = getattr(related_state, "_pending_mutations", None)  # pyright: ignore[reportUnknownArgumentType]
            added_items: Any = getattr(pending.get(back_attr), "added_items", None) if pending else None
            if added_items is not None and instance in added_items:
                added_items.discard(instance)


def _collection_kind(collection_class: Any) -> type[Any]:
    """Resolve a SQLAlchemy relationship ``collection_class`` via ``duck_type_collection``."""
    if collection_class is None or collection_class is list:
        return list
    if collection_class is set or collection_class is dict:
        return cast("type[Any]", collection_class)

    target: Any = collection_class
    if not isinstance(target, type) and callable(target):
        try:
            target = target()
        except TypeError:
            return list
    return duck_type_collection(target) or list


def _hydrate_relationship_item(item: Any, related_model: type[ModelT]) -> Any:
    """Convert a mapping or msgspec ``Struct`` item into ``related_model``, passing existing instances through."""
    if isinstance(item, Mapping):
        return model_from_dict(related_model, **cast("Mapping[str, Any]", item))
    if is_msgspec_struct(item):
        return model_from_dict(related_model, **schema_dump(item))
    return item


def _convert_relationship_value(
    value: Any,
    related_model: type[ModelT],
    is_collection: bool,
    *,
    collection_class: Any = None,
    collection_kind: Optional[type[Any]] = None,
) -> Any:
    """Convert a relationship value, handling mappings, lists, tuples, sets, and instances.

    Args:
        value: The value to convert (mapping, list, tuple, set, model instance, or None).
        related_model: The SQLAlchemy model class for the relationship.
        is_collection: Whether this is a collection relationship (``uselist=True``).
        collection_class: Optional SQLAlchemy relationship ``collection_class``.
        collection_kind: Optional pre-resolved Python container kind (`list`, `set`, or `dict`).

    Returns:
        Converted value appropriate for the relationship type.
    """
    if value is None:
        return None

    if not is_collection:
        return _hydrate_relationship_item(value, related_model)

    kind = collection_kind if collection_kind is not None else _collection_kind(collection_class)
    if kind is dict:
        if isinstance(value, Mapping):
            mapping = cast("Mapping[Any, Any]", value)  # type: ignore[redundant-cast]
            return {k: _hydrate_relationship_item(v, related_model) for k, v in mapping.items()}
        return value

    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_hydrate_relationship_item(item, related_model) for item in cast("Iterable[Any]", value)]
        return set(items) if kind is set else items

    hydrated = _hydrate_relationship_item(value, related_model)
    return {hydrated} if kind is set else [hydrated]

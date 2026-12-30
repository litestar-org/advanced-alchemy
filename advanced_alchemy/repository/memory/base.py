# ruff: noqa: PLR0911
import builtins
import contextlib
import datetime as dt
import functools
import re
from collections import abc, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from inspect import isclass, signature
from typing import TYPE_CHECKING, Any, Generic, List, Literal, Optional, Union, cast, overload

from sqlalchemy import BinaryExpression, BooleanClauseList, Column, ColumnElement, inspect, or_
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.exc import InvalidRequestError, NoInspectionAvailable
from sqlalchemy.orm import (
    MANYTOONE,
    ONETOMANY,
    InstrumentedAttribute,
    RelationshipProperty,
    Session,
    class_mapper,
    object_mapper,
)
from sqlalchemy.orm.exc import UnmappedClassError
from sqlalchemy.sql import operators as sql_op
from sqlalchemy.sql.elements import (
    BindParameter,
    ClauseList,
    ExpressionClauseList,
    False_,
    Grouping,
    Null,
    True_,
    UnaryExpression,
)
from typing_extensions import TypeVar

from advanced_alchemy.exceptions import AdvancedAlchemyError, IntegrityError, RepositoryError
from advanced_alchemy.filters import (
    VALID_OPERATORS,
    BeforeAfterFilter,
    BooleanFilter,
    ComparisonFilter,
    CursorFilter,
    ExistsFilter,
    FilterGroup,
    InCollectionFilter,
    LimitOffsetFilter,
    MultiFilter,
    NotExistsFilter,
    NotInCollectionFilter,
    NotInSearchFilter,
    NotNullFilter,
    NullFilter,
    OnBeforeAfterFilter,
    OrderByFilter,
    RelationshipFilter,
    SearchFilter,
    StatementFilter,
)
from advanced_alchemy.operations import validate_identifier
from advanced_alchemy.repository._util import (
    allows_explicit_none_update,
    column_has_defaults,
    compare_values,
    get_primary_key_info,
    snapshot_and_detach_relationships,
    was_attribute_set,
)
from advanced_alchemy.repository.typing import (
    _MISSING,  # pyright: ignore[reportPrivateUsage]
    MISSING,
    ModelT,
)
from advanced_alchemy.utils.deprecation import warn_deprecation

if TYPE_CHECKING:
    from sqlalchemy.orm import Mapper


CollectionT = TypeVar("CollectionT")
T = TypeVar("T")
AnyObject = TypeVar("AnyObject", bound="Any")

_MOCK_M2O_SNAPSHOT_KEY = "_aa_mock_m2o_snapshot"


class _NotSet:
    pass


class _DuplicateStoreKeyError(KeyError):
    """Internal marker raised when adding a duplicate key to :class:`InMemoryStore`."""


class MockDialect(DefaultDialect):
    """Lightweight SQLAlchemy dialect used by in-memory mock repositories."""

    name = "mock"


class InMemoryStore(Generic[T]):
    def __init__(self) -> None:
        self._store: dict[Any, T] = {}

    def key(self, obj: T) -> Any:
        return hash(obj)

    def add(self, obj: T) -> T:
        if (key := self.key(obj)) not in self._store:
            self._store[key] = obj
            return obj
        raise _DuplicateStoreKeyError(key)

    def update(self, obj: T) -> T:
        key = self._resolve_key(self.key(obj))
        self._store[key] = obj
        return obj

    @overload
    def get(self, key: Any, default: type[_NotSet] = _NotSet) -> T: ...

    @overload
    def get(self, key: Any, default: AnyObject) -> "Union[T, AnyObject]": ...

    def get(
        self, key: Any, default: "Union[AnyObject, type[_NotSet]]" = _NotSet
    ) -> "Union[T, AnyObject]":  # pragma: no cover
        """Get the object identified by `key`, or return `default` if set or raise a `KeyError` otherwise

        Args:
            key: The key to test
            default: Value to return if key is not present. Defaults to _NotSet.

        Raises:
            KeyError: Raised if key is not present

        Returns:
            The object identified by key
        """
        try:
            key = self._resolve_key(key)
        except KeyError as error:
            if isclass(default) and not issubclass(default, _NotSet):  # pyright: ignore[reportUnnecessaryIsInstance]
                return cast("AnyObject", default)
            raise KeyError from error
        return self._store[key]

    def get_or_none(self, key: Any, default: Any = None) -> "Union[T, None]":
        with contextlib.suppress(KeyError):
            return self.get(key)
        return cast("Union[T, None]", default)

    def remove(self, key: Any) -> T:
        return self._store.pop(self._resolve_key(key))

    def get_all(self) -> List[T]:
        return list(self._store.values())

    def list(self) -> List[T]:
        """.. deprecated:: 1.10.0
        Use :meth:`get_all` instead.
        """
        warn_deprecation(
            version="1.10.0",
            deprecated_name="list",
            kind="method",
            removal_in="2.0.0",
            alternative="get_all",
        )
        return self.get_all()

    def remove_all(self) -> None:
        self._store = {}

    def __contains__(self, obj: T) -> bool:
        try:
            self._resolve_key(self.key(obj))
        except KeyError:
            return False
        else:
            return True

    def __bool__(self) -> bool:
        return bool(self._store)

    def _resolve_key(self, key: Any) -> Any:
        """Test different key representations

        Args:
            key: The key to test

        Raises:
            KeyError: Raised if key is not present

        Returns:
            The key representation that is present in the store
        """
        for key_ in (key, str(key)):
            if key_ in self._store:
                return key_
        raise KeyError


class MultiStore(Generic[T]):
    def __init__(self, store_type: "type[InMemoryStore[T]]") -> None:
        self.store_type = store_type
        self._store: defaultdict[Any, InMemoryStore[T]] = defaultdict(store_type)

    def add(self, identity: Any, obj: T) -> T:
        return self._store[identity].add(obj)

    def store(self, identity: Any) -> "InMemoryStore[T]":
        return self._store[identity]

    def identity(self, obj: T) -> Any:
        return type(obj)

    def remove_all(self) -> None:
        self._store = defaultdict(self.store_type)


class SQLAlchemyInMemoryStore(InMemoryStore[ModelT]):
    id_attribute: str = "id"

    @staticmethod
    def changed_attrs(data: ModelT) -> "Iterable[str]":
        res: List[str] = []
        try:
            mapper = inspect(data)
        except NoInspectionAvailable as exc:
            msg = f"Cannot inspect {data.__class__} model"
            raise AdvancedAlchemyError(msg) from exc
        if mapper is None:
            msg = f"Cannot inspect {data.__class__} model"
            raise AdvancedAlchemyError(msg)
        for column in mapper.mapper.columns:
            field_name = mapper.mapper.get_property_by_column(column).key
            new_field_value = getattr(data, field_name, MISSING)
            if new_field_value is MISSING:
                continue
            if was_attribute_set(data, mapper, field_name):
                res.append(field_name)
        for relationship in mapper.mapper.relationships:
            if relationship.viewonly or relationship.lazy in {"write_only", "dynamic"}:
                continue
            if relationship.lazy in {"raise", "raise_on_sql"} and relationship.key not in data.__dict__:
                continue
            if was_attribute_set(data, mapper, relationship.key):
                res.append(relationship.key)
        return res

    def key(self, obj: ModelT) -> str:
        """Generate a store key from a model instance.

        Supports both single and composite primary keys.

        Args:
            obj: Model instance to generate key from.

        Returns:
            String key for storage. For composite keys, returns tuple representation.
        """
        _pk_columns, pk_attr_names = get_primary_key_info(type(obj))
        if len(pk_attr_names) > 1:
            pk_values = tuple(getattr(obj, attr_name) for attr_name in pk_attr_names)
            return str(pk_values)
        attr_name = pk_attr_names[0] if pk_attr_names else self.id_attribute
        return str(getattr(obj, attr_name, getattr(obj, self.id_attribute, None)))

    def add(self, obj: ModelT) -> ModelT:
        self._set_defaults(obj)
        self._update_fks(obj, update_remote=False)
        return self._add_prepared(obj)

    def _add_prepared(self, obj: ModelT) -> ModelT:
        added = super().add(obj)
        key = self.key(added)
        try:
            self._update_fks(added)
        except Exception:
            with contextlib.suppress(KeyError):
                self.remove(key)
            raise
        self.sync_relationship_snapshot(added)
        return added

    def update(self, obj: ModelT) -> ModelT:
        existing = self.get(self.key(obj))
        prev_snapshot = self._get_relationship_snapshot(existing)
        mapper = object_mapper(existing)
        explicit_none = allows_explicit_none_update(inspect(obj, raiseerr=False))

        applied_columns: set[str]
        explicit_relationships: set[str]
        if obj is not existing:
            applied_columns, explicit_relationships = self._apply_external_updates(
                obj,
                existing,
                mapper,
                explicit_none=explicit_none,
            )
        else:
            applied_columns = set()
            explicit_relationships = set()
            for attr in self.changed_attrs(obj):
                if attr in mapper.relationships:
                    continue
                if getattr(obj, attr, MISSING) is None:
                    self._validate_none_column(existing, mapper, attr, explicit_none=True)

        self._reconcile_many_to_one_relationships(
            existing,
            mapper,
            prev_snapshot,
            is_same_instance=(obj is existing),
            applied_columns=applied_columns,
            explicit_relationships=explicit_relationships,
        )
        self._update_fks(existing)
        self._unlink_stale_many_to_one_relationships(
            existing,
            mapper,
            prev_snapshot,
            explicit_relationships=explicit_relationships,
        )
        updated = super().update(existing)
        self.sync_relationship_snapshot(updated)
        return updated

    @staticmethod
    def _many_to_one_local_attrs(
        mapper: "Mapper[Any]",
        relationship: RelationshipProperty[Any],
    ) -> tuple[str, ...]:
        if relationship.direction is not MANYTOONE or relationship.uselist:
            return ()
        pairs = relationship.local_remote_pairs or ()
        attrs: list[str] = []
        for local_col, _remote_col in pairs:
            try:
                attrs.append(mapper.get_property_by_column(local_col).key)
            except InvalidRequestError:
                return ()
        return tuple(attrs)

    @staticmethod
    def _many_to_one_sync_attrs(
        mapper: "Mapper[Any]",
        relationship: RelationshipProperty[Any],
    ) -> tuple[str, ...]:
        if relationship.direction is not MANYTOONE or relationship.uselist:
            return ()
        pairs = relationship.synchronize_pairs or ()
        attrs: list[str] = []
        for _remote_col, local_col in pairs:
            try:
                attrs.append(mapper.get_property_by_column(local_col).key)
            except InvalidRequestError:
                return ()
        return tuple(attrs)

    @classmethod
    def sync_relationship_snapshot(cls, obj: Any) -> None:
        """Record the persisted many-to-one FK and relationship state on ``obj``.

        Args:
            obj: Stored model instance whose many-to-one state should be snapshotted.
        """
        try:
            state: Any = inspect(obj, raiseerr=False)
        except (NoInspectionAvailable, TypeError, ValueError):
            return
        mapper: Optional[Mapper[Any]] = getattr(state, "mapper", None)
        if state is None or mapper is None or not hasattr(state, "info"):
            return
        snapshot: dict[str, tuple[tuple[Any, ...], Any]] = {}
        for relationship in mapper.relationships:
            fk_attrs = cls._many_to_one_local_attrs(mapper, relationship)
            if not fk_attrs:
                continue
            fk_values = tuple(getattr(obj, attr, None) for attr in fk_attrs)
            rel_value = obj.__dict__.get(relationship.key)
            snapshot[relationship.key] = (fk_values, rel_value)
        state.info[_MOCK_M2O_SNAPSHOT_KEY] = snapshot

    @staticmethod
    def _get_relationship_snapshot(obj: ModelT) -> dict[str, tuple[tuple[Any, ...], Any]]:
        try:
            state: Any = inspect(obj, raiseerr=False)
        except (NoInspectionAvailable, TypeError, ValueError):
            return {}
        info: Any = getattr(state, "info", None)
        if not isinstance(info, Mapping):
            return {}
        raw = cast("Mapping[str, Any]", info).get(_MOCK_M2O_SNAPSHOT_KEY)
        if isinstance(raw, dict):
            return cast("dict[str, tuple[tuple[Any, ...], Any]]", raw)
        return {}

    @staticmethod
    def _validate_none_column(
        existing: ModelT,
        mapper: "Mapper[Any]",
        attr: str,
        *,
        explicit_none: bool,
    ) -> bool:
        prop: Any = mapper.attrs.get(attr)
        prop_columns: list[Column[Any]] = list(getattr(prop, "columns", ()))
        if prop_columns and not explicit_none and column_has_defaults(prop_columns[0]):
            return False
        if any(not col.nullable and not col.primary_key for col in prop_columns):
            msg = f"Column '{attr}' on {existing.__class__.__name__} cannot be None"
            raise IntegrityError(msg)
        return True

    def _apply_external_updates(
        self,
        obj: ModelT,
        existing: ModelT,
        mapper: "Mapper[Any]",
        *,
        explicit_none: bool,
    ) -> tuple[set[str], set[str]]:
        obj_state: Any = inspect(obj, raiseerr=False)
        detached_relationships = snapshot_and_detach_relationships(obj, obj_state) if obj_state is not None else {}
        applied_columns: set[str] = set()
        explicit_relationships: set[str] = set()
        pending_updates: list[tuple[str, Any, bool]] = []
        pending_columns: set[str] = set()
        cleared_relationships: set[str] = set()

        for attr in self.changed_attrs(obj):
            is_relationship = attr in mapper.relationships
            new_value = detached_relationships[attr] if attr in detached_relationships else getattr(obj, attr, MISSING)
            existing_value = existing.__dict__.get(attr) if is_relationship else getattr(existing, attr, MISSING)
            if (
                not is_relationship
                and new_value is None
                and not self._validate_none_column(
                    existing,
                    mapper,
                    attr,
                    explicit_none=explicit_none,
                )
            ):
                continue
            if is_relationship:
                if new_value is None:
                    explicit_relationships.add(attr)
                    cleared_relationships.add(attr)
                if new_value is not MISSING and new_value is not existing_value:
                    explicit_relationships.add(attr)
                    pending_updates.append((attr, new_value, True))
            elif new_value is not MISSING and not compare_values(existing_value, new_value):
                pending_updates.append((attr, new_value, False))
                pending_columns.add(attr)

        self._validate_cleared_many_to_one_fks(
            existing,
            mapper,
            cleared_relationships=cleared_relationships,
            pending_columns=pending_columns,
        )

        for attr, new_value, is_relationship in pending_updates:
            setattr(existing, attr, new_value)
            if not is_relationship:
                applied_columns.add(attr)

        return applied_columns, explicit_relationships

    @staticmethod
    def _first_non_nullable_fk_attr(
        mapper: "Mapper[Any]",
        fk_attrs: tuple[str, ...],
    ) -> Optional[str]:
        for attr in fk_attrs:
            prop: Any = mapper.attrs.get(attr)
            prop_columns: list[Column[Any]] = list(getattr(prop, "columns", ()))
            if any(not col.nullable or col.primary_key for col in prop_columns):
                return attr
        return None

    def _validate_cleared_many_to_one_fks(
        self,
        existing: ModelT,
        mapper: "Mapper[Any]",
        *,
        cleared_relationships: set[str],
        pending_columns: set[str],
    ) -> None:
        if not cleared_relationships:
            return
        for rel_key in cleared_relationships:
            relationship = mapper.relationships.get(rel_key)
            if relationship is None or relationship.viewonly:
                continue
            join_attrs = self._many_to_one_local_attrs(mapper, relationship)
            sync_attrs = self._many_to_one_sync_attrs(mapper, relationship)
            if not sync_attrs or any(attr in pending_columns for attr in join_attrs):
                continue
            if not any(getattr(existing, attr, None) is not None for attr in sync_attrs):
                continue
            if (non_nullable_attr := self._first_non_nullable_fk_attr(mapper, sync_attrs)) is not None:
                msg = f"Column '{non_nullable_attr}' on {existing.__class__.__name__} cannot be None"
                raise IntegrityError(msg)

    def _reconcile_many_to_one_relationships(
        self,
        existing: ModelT,
        mapper: "Mapper[Any]",
        prev_snapshot: Mapping[str, tuple[tuple[Any, ...], Any]],
        *,
        is_same_instance: bool,
        applied_columns: set[str],
        explicit_relationships: set[str],
    ) -> None:
        """Keep many-to-one relationships and foreign keys consistent before ``_update_fks``.

        - When a foreign key changed without an explicit relationship update, unlink the stale
          parent (including ``viewonly`` relationships) so ``_update_fks`` does not overwrite the new
          foreign key and subsequent relinking refreshes the relationship.
        - When a writable relationship was explicitly cleared to ``None`` without a foreign key
          change, clear the nullable foreign key columns (or raise ``IntegrityError`` for
          non-nullable or PK ones) so subsequent relinking does not restore the old parent.
        """
        for relationship in mapper.relationships:
            fk_attrs = self._many_to_one_local_attrs(mapper, relationship)
            if not fk_attrs:
                continue
            curr_fk = tuple(getattr(existing, attr, None) for attr in fk_attrs)
            curr_rel = existing.__dict__.get(relationship.key)
            prev_entry = prev_snapshot.get(relationship.key)
            if is_same_instance:
                if prev_entry is None:
                    continue
                prev_fk, prev_rel = prev_entry
                fk_changed = any(not compare_values(old, new) for old, new in zip(prev_fk, curr_fk))
                rel_changed = curr_rel is not prev_rel
            else:
                prev_rel = prev_entry[1] if prev_entry is not None else None
                fk_changed = any(attr in applied_columns for attr in fk_attrs)
                rel_changed = relationship.key in explicit_relationships

            if fk_changed and not rel_changed:
                if curr_rel is not None:
                    setattr(existing, relationship.key, None)
            elif not relationship.viewonly and rel_changed and curr_rel is None and not fk_changed:
                sync_attrs = self._many_to_one_sync_attrs(mapper, relationship)
                if not sync_attrs or not any(getattr(existing, attr, None) is not None for attr in sync_attrs):
                    continue
                if (non_nullable_attr := self._first_non_nullable_fk_attr(mapper, sync_attrs)) is not None:
                    if prev_rel is not None:
                        setattr(existing, relationship.key, prev_rel)
                    msg = f"Column '{non_nullable_attr}' on {existing.__class__.__name__} cannot be None"
                    raise IntegrityError(msg)
                for attr in sync_attrs:
                    setattr(existing, attr, None)

    def _unlink_stale_many_to_one_relationships(
        self,
        existing: ModelT,
        mapper: "Mapper[Any]",
        prev_snapshot: Mapping[str, tuple[tuple[Any, ...], Any]],
        *,
        explicit_relationships: set[str],
    ) -> None:
        """Unlink untouched sibling many-to-one relationships whose backing FK changed."""
        for relationship in mapper.relationships:
            if relationship.key in explicit_relationships:
                continue
            prev_entry = prev_snapshot.get(relationship.key)
            if prev_entry is None:
                continue
            fk_attrs = self._many_to_one_local_attrs(mapper, relationship)
            if not fk_attrs:
                continue
            prev_fk, prev_rel = prev_entry
            curr_rel = existing.__dict__.get(relationship.key)
            if curr_rel is None or curr_rel is not prev_rel:
                continue
            curr_fk = tuple(getattr(existing, attr, None) for attr in fk_attrs)
            if any(not compare_values(old, new) for old, new in zip(prev_fk, curr_fk)):
                setattr(existing, relationship.key, None)

    def _update_relationship(self, data: ModelT, ref: ModelT) -> None:  # pragma: no cover
        """Set unset scalar relationships on ``data`` targeting ``ref``'s class to ``ref``.

        Args:
            data: Model instance on which to update relationships.
            ref: Target model instance to set on ``data`` relationships.
        """
        ref_mapper = object_mapper(ref)
        data_mapper = object_mapper(data)
        for relationship in data_mapper.relationships:
            if (
                relationship.uselist
                or relationship.viewonly
                or relationship.secondary is not None
                or relationship.lazy in {"write_only", "dynamic"}
            ):
                continue
            if data.__dict__.get(relationship.key) is None and relationship.mapper.class_ is ref_mapper.class_:
                setattr(data, relationship.key, ref)

    @staticmethod
    def _resolve_relationship_attr_pairs(
        ref_mapper: "Mapper[Any]",
        relationship: RelationshipProperty[Any],
    ) -> list[tuple[str, str]]:
        pairs = relationship.synchronize_pairs or ()
        attr_pairs: list[tuple[str, str]] = []
        is_many_to_one = relationship.direction is MANYTOONE
        for source_col, dest_col in pairs:
            local_col, remote_col = (dest_col, source_col) if is_many_to_one else (source_col, dest_col)
            if not local_col.key or not remote_col.key:
                msg = f"Cannot update relationship {relationship} for model {ref_mapper.class_}"
                raise AdvancedAlchemyError(msg)
            try:
                local_attr = ref_mapper.get_property_by_column(local_col).key
                remote_attr = relationship.mapper.get_property_by_column(remote_col).key
            except InvalidRequestError:
                return []
            attr_pairs.append((local_attr, remote_attr))
        return attr_pairs

    def _sync_remote_child(self, child: Any, parent: ModelT, attr_pairs: list[tuple[str, str]]) -> bool:
        child_prev_snapshot = self._get_relationship_snapshot(child)
        fk_changed = False
        for local_attr, remote_attr in attr_pairs:
            if (local_value := getattr(parent, local_attr)) is not None and not compare_values(
                getattr(child, remote_attr, MISSING),
                local_value,
            ):
                setattr(child, remote_attr, local_value)
                fk_changed = True
        if fk_changed:
            with contextlib.suppress(NoInspectionAvailable, UnmappedClassError):
                self._unlink_stale_many_to_one_relationships(
                    child,
                    object_mapper(child),
                    child_prev_snapshot,
                    explicit_relationships=set(),
                )
        self._update_relationship(child, parent)
        self.sync_relationship_snapshot(child)
        return fk_changed

    def _update_fks(self, data: ModelT, *, update_remote: bool = True) -> bool:  # pragma: no cover
        """Update foreign key fields according to their corresponding relationships.

        Args:
            data: Instance to be updated.
            update_remote: Whether to also propagate foreign keys and back-references
                to related instances. Set to ``False`` before duplicate-key validation
                so a rejected insert does not mutate existing related objects.

        Returns:
            ``True`` if any foreign key attribute value was changed.
        """
        changed = False
        ref_mapper = object_mapper(data)
        for relationship in ref_mapper.relationships:
            if (
                relationship.viewonly
                or relationship.secondary is not None
                or relationship.lazy in {"write_only", "dynamic"}
            ):
                continue
            value = data.__dict__.get(relationship.key)
            if not value:
                continue
            attr_pairs = self._resolve_relationship_attr_pairs(ref_mapper, relationship)
            if not attr_pairs:
                continue
            if relationship.uselist:
                if not update_remote:
                    continue
                for elem in value:
                    if self._sync_remote_child(elem, data, attr_pairs):
                        changed = True
                if isinstance(value, list):
                    setattr(data, relationship.key, type(value)(set(value)))  # pyright: ignore[reportUnknownArgumentType]
            elif relationship.direction is MANYTOONE:
                for local_attr, remote_attr in attr_pairs:
                    if (remote_value := getattr(value, remote_attr)) is not None and not compare_values(
                        getattr(data, local_attr, MISSING),
                        remote_value,
                    ):
                        setattr(data, local_attr, remote_value)
                        changed = True
                if update_remote:
                    self._update_relationship(value, data)
            elif (
                update_remote
                and relationship.direction is ONETOMANY
                and self._sync_remote_child(value, data, attr_pairs)
            ):
                changed = True
        return changed

    def _set_defaults(self, data: ModelT) -> None:
        """Set fields with dynamic defaults.

        Args:
            data: Instance to be updated
        """
        mapper = object_mapper(data)
        for elem in mapper.c:
            attr_name = mapper.get_property_by_column(elem).key
            default = getattr(elem, "default", MISSING)
            value = getattr(data, attr_name, MISSING)
            if value is None and not isinstance(default, _MISSING) and default is not None:
                if default.is_scalar:
                    default_value: Any = default.arg
                elif default.is_callable:
                    default_callable = default.arg.__func__ if isinstance(default.arg, staticmethod) else default.arg  # pyright: ignore[reportUnknownMemberType]
                    if (
                        hasattr(builtins, default_callable.__name__)
                        or "context" not in signature(default_callable).parameters
                    ):
                        default_value = default.arg({})  # pyright: ignore
                    else:
                        continue
                else:
                    continue
                setattr(data, attr_name, default_value)


class SQLAlchemyMultiStore(MultiStore[ModelT]):
    def add(self, identity: Any, obj: ModelT) -> ModelT:
        new = self._prepare_new(obj)
        added: list[tuple[SQLAlchemyInMemoryStore[ModelT], str]] = []
        try:
            for store, key, relation in new:
                store._add_prepared(relation)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                added.append((store, key))
            for _, _, relation in new:
                self.relink_relationships(relation)
        except Exception:
            for store, key in reversed(added):
                with contextlib.suppress(KeyError):
                    store.remove(key)
            raise
        return obj

    def _prepare_new(self, obj: ModelT) -> "list[tuple[SQLAlchemyInMemoryStore[ModelT], str, ModelT]]":
        """Fill in keys on the new instances and reject duplicates before anything is saved.

        Args:
            obj: The instance being added

        Raises:
            _DuplicateStoreKeyError: If a key is already stored or used twice

        Returns:
            The store, key and instance for each new instance
        """
        new: list[tuple[SQLAlchemyInMemoryStore[ModelT], ModelT]] = []
        for relation in self._new_instances(obj):
            store = cast("SQLAlchemyInMemoryStore[ModelT]", self.store(self.identity(relation)))
            if store.get_or_none(store.key(relation)) is not relation:
                new.append((store, relation))
        for store, relation in new:
            store._set_defaults(relation)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self._set_missing_ids([relation for _, relation in new])
        new_ids = {id(relation) for _, relation in new}
        for _ in range(len(new)):
            changed = False
            for store, relation in new:
                if store._update_fks(relation, update_remote=False):  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                    changed = True
                if self._copy_keys_to_new_children(relation, new_ids):
                    changed = True
            if not changed:
                break

        prepared: list[tuple[SQLAlchemyInMemoryStore[ModelT], str, ModelT]] = []
        seen: set[tuple[Any, str]] = set()
        for store, relation in new:
            key = store.key(relation)
            seen_key = (self.identity(relation), key)
            if relation in store or seen_key in seen:
                raise _DuplicateStoreKeyError(key)
            seen.add(seen_key)
            prepared.append((store, key, relation))
        return prepared

    @staticmethod
    def _shared_id_root(mapper: "Mapper[Any]") -> "Mapper[Any]":
        """Return the topmost non-concrete mapper sharing a table and ID space with ``mapper``."""
        root = mapper
        while root.inherits is not None and not root.concrete:
            root = root.inherits
        return root

    def _set_missing_ids(self, new: "list[ModelT]") -> None:
        """Give new rows the next free integer ID, like the database would.

        Models that share a base table via single- or joined-table inheritance share one set of IDs.

        Args:
            new: The instances being added
        """
        for relation in new:
            mapper = self._shared_id_root(object_mapper(relation))
            column = cast("Optional[Column[Any]]", getattr(mapper.local_table, "autoincrement_column", None))
            if column is None:
                continue
            attr_name = mapper.get_property_by_column(column).key
            if getattr(relation, attr_name) is not None:
                continue
            rows = [row for row in new if self._shared_id_root(object_mapper(row)) is mapper]
            for model in mapper.self_and_descendants:
                if model.class_ in self._store and self._shared_id_root(model) is mapper:
                    rows.extend(self.store(model.class_).get_all())
            max_id = max(
                (val for row in rows if isinstance(val := getattr(row, attr_name), int) and not isinstance(val, bool)),
                default=0,
            )
            setattr(relation, attr_name, max(max_id, 0) + 1)

    @staticmethod
    def _copy_keys_to_new_children(parent: ModelT, new_ids: set[int]) -> bool:
        """Copy the parent key to its new children, leaving stored children alone.

        Args:
            parent: The instance that owns the children.
            new_ids: ``id()`` of every instance being added.

        Returns:
            ``True`` if any child foreign key attribute was changed.
        """
        changed = False
        mapper = object_mapper(parent)
        for relationship in mapper.relationships:
            if (
                relationship.direction is not ONETOMANY
                or relationship.viewonly
                or relationship.secondary is not None
                or relationship.lazy in {"write_only", "dynamic"}
            ):
                continue
            value: Any = parent.__dict__.get(relationship.key)
            if not value:
                continue
            for child in value if relationship.uselist else (value,):
                if id(child) not in new_ids:
                    continue
                for local, remote in relationship.synchronize_pairs or ():
                    try:
                        local_attr = mapper.get_property_by_column(local).key
                        remote_attr = relationship.mapper.get_property_by_column(remote).key
                    except InvalidRequestError:
                        continue
                    parent_key = getattr(parent, local_attr)
                    if parent_key is not None and not compare_values(getattr(child, remote_attr, MISSING), parent_key):
                        setattr(child, remote_attr, parent_key)
                        changed = True
        return changed

    @staticmethod
    def _new_instances(instance: ModelT) -> "Iterable[ModelT]":
        session = Session()
        session.add(instance)
        relations = list(session.new)
        session.expunge_all()
        return relations

    def relink_relationships(self, data: ModelT) -> None:
        """Relink many-to-one relationships from foreign keys and refresh snapshot state.

        Also refreshes loaded one-to-many child instances whose foreign keys may have changed
        during a parent-side update.

        Args:
            data: The model instance to update.
        """
        try:
            obj_mapper = object_mapper(data)
        except (NoInspectionAvailable, UnmappedClassError):
            return
        visited: set[int] = {id(data)}
        self._set_relationships_for_fks(data)
        for relationship in obj_mapper.relationships:
            if (
                relationship.direction is not ONETOMANY
                or relationship.viewonly
                or relationship.secondary is not None
                or relationship.lazy in {"write_only", "dynamic"}
            ):
                continue
            value = data.__dict__.get(relationship.key)
            if not value:
                continue
            children = value if relationship.uselist else (value,)
            for child in children:
                if child is None or id(child) in visited:
                    continue
                visited.add(id(child))
                with contextlib.suppress(NoInspectionAvailable, UnmappedClassError):
                    self._set_relationships_for_fks(child)

    def _set_relationships_for_fks(self, data: ModelT) -> None:
        """Set many-to-one relationships matching populated foreign keys on the instance.

        Args:
            data: The model instance to update.
        """
        obj_mapper = object_mapper(data)
        state = inspect(data, raiseerr=False)
        new_attrs: dict[str, Any] = state.dict if state is not None else {}

        for relationship in obj_mapper.relationships:
            if relationship.uselist or relationship.direction is not MANYTOONE:
                continue
            if new_attrs.get(relationship.key) is not None:
                continue
            lookup_key = self._resolve_fk_lookup_key(obj_mapper, relationship, new_attrs)
            if lookup_key is None:
                continue
            for target_mapper in relationship.mapper.self_and_descendants:
                target_cls = target_mapper.class_
                if target_cls not in self._store:
                    continue
                try:
                    obj = self.store(target_cls).get(lookup_key)
                except KeyError:
                    continue
                setattr(data, relationship.key, obj)
                break
        SQLAlchemyInMemoryStore.sync_relationship_snapshot(data)

    @staticmethod
    def _resolve_fk_lookup_key(
        obj_mapper: "Mapper[Any]",
        relationship: RelationshipProperty[Any],
        new_attrs: Mapping[str, Any],
    ) -> Any:
        pairs = relationship.local_remote_pairs or ()
        remote_mapper = relationship.mapper
        pk_columns = remote_mapper.primary_key
        if not pairs or len(pairs) != len(pk_columns):
            return None
        remote_key_to_local: dict[str, ColumnElement[Any]] = {}
        for local_col, remote_col in pairs:
            try:
                remote_attr = remote_mapper.get_property_by_column(remote_col).key
            except InvalidRequestError:
                return None
            remote_key_to_local[remote_attr] = local_col
        fk_values: list[Any] = []
        for pk_col in pk_columns:
            try:
                pk_attr = remote_mapper.get_property_by_column(pk_col).key
            except InvalidRequestError:
                return None
            matched_local_col = remote_key_to_local.get(pk_attr)
            if matched_local_col is None:
                return None
            try:
                attr_name = obj_mapper.get_property_by_column(matched_local_col).key
            except InvalidRequestError:
                return None
            if attr_name not in new_attrs or new_attrs[attr_name] is None:
                return None
            fk_values.append(new_attrs[attr_name])
        return fk_values[0] if len(fk_values) == 1 else tuple(fk_values)


class InMemoryFilterEvaluator:
    """Synchronous filter, ordering, pagination, and SQLAlchemy AST evaluator for in-memory repositories."""

    @staticmethod
    def resolve_attr_value(item: Any, field_name: str) -> Any:
        """Resolve scalar or dotted to-one attribute value on ``item``."""
        current = item
        for part in field_name.split("."):
            if current is None:
                return None
            current = getattr(current, part)
        return current

    @staticmethod
    def _relationship_collection_filter(
        result: List[ModelT],
        field_str: str,
        values: Collection[Any],
        *,
        negate: bool,
    ) -> Optional[RelationshipFilter]:
        """Convert relationship ``InCollectionFilter``/``NotInCollectionFilter`` to a ``RelationshipFilter``."""
        if not result:
            return None
        info = inspect(type(result[0]), raiseerr=False)
        if info is None or not hasattr(info, "mapper"):
            return None
        rel_prop = info.mapper.relationships.get(field_str)
        if rel_prop is None:
            return None
        pk_cols = rel_prop.mapper.primary_key
        if len(pk_cols) != 1 or not pk_cols[0].key:
            msg = (
                f"Relationship collection filtering on '{field_str}' requires a single-column primary key "
                f"on related model {rel_prop.mapper.class_.__name__}"
            )
            raise ValueError(msg)
        return RelationshipFilter(
            relationship=field_str,
            filters=[
                InCollectionFilter(field_name=rel_prop.mapper.get_property_by_column(pk_cols[0]).key, values=values)
            ],
            negate=negate,
        )

    @classmethod
    def filter_by_relationship(cls, result: List[ModelT], filter_: RelationshipFilter) -> List[ModelT]:
        """Evaluate :class:`~advanced_alchemy.filters.RelationshipFilter` across loaded ORM attributes."""
        raw_hops = filter_._normalize_hops()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        hops: list[str] = []
        for hop in raw_hops:
            if isinstance(hop, str):
                validate_identifier(hop, "relationship")
                hops.append(hop)
            else:
                hops.append(hop.key)
        hop_tuple = tuple(hops)
        matched: List[ModelT] = []
        for item in result:
            cls._validate_relationship_hops(type(item), raw_hops, hop_tuple)
            has_match = cls._matches_relationship_hops(item, hop_tuple, filter_.filters)
            if (not has_match) if filter_.negate else has_match:
                matched.append(item)
        return matched

    @staticmethod
    def _validate_relationship_hops(
        model_cls: type[Any],
        raw_hops: tuple[Any, ...],
        hop_names: tuple[str, ...],
    ) -> None:
        """Validate relationship ownership and existence when ``model_cls`` is SQLAlchemy-mapped."""
        try:
            current_cls: Any = class_mapper(model_cls).class_
        except UnmappedClassError:
            return
        for raw_hop, hop_name in zip(raw_hops, hop_names):
            mapper: Any = class_mapper(current_cls)
            if isinstance(raw_hop, InstrumentedAttribute):
                owner_cls = raw_hop.parent.class_
                owner_matches = issubclass(mapper.class_, owner_cls) or issubclass(owner_cls, mapper.class_)
                if not owner_matches:
                    msg = f"Relationship '{hop_name}' does not belong to model {mapper.class_.__name__}"
                    raise ValueError(msg)
            rel_prop = mapper.relationships.get(hop_name)
            if rel_prop is None:
                msg = f"Relationship '{hop_name}' not found on model {mapper.class_.__name__}"
                raise ValueError(msg)
            current_cls = rel_prop.mapper.class_

    @classmethod
    def _matches_relationship_hops(
        cls,
        instance: Any,
        hops: tuple[str, ...],
        leaf_filters: Any,
    ) -> bool:
        """Recursively traverse loaded relationship hops and evaluate ``leaf_filters``."""
        if not hops:
            return cls.matches_all(instance, leaf_filters)
        head, *tail = hops
        related: Any = getattr(instance, head, None)
        if related is None:
            return False
        if isinstance(related, Collection) and not isinstance(related, (str, bytes, Mapping)):
            candidates: list[Any] = [candidate for candidate in cast("Iterable[Any]", related) if candidate is not None]
        else:
            candidates = [related]
        return any(cls._matches_relationship_hops(candidate, tuple(tail), leaf_filters) for candidate in candidates)

    @classmethod
    def matches_all(cls, instance: Any, filters: Any) -> bool:
        """Return whether a single object satisfies all predicates in ``filters``."""
        return bool(cls.apply_filters([instance], *filters, apply_pagination=False))

    @staticmethod
    def extract_field_name(field: "Union[str, ColumnElement[Any], InstrumentedAttribute[Any]]") -> str:
        """Extract string field name from string, InstrumentedAttribute, or Column."""
        if isinstance(field, str):
            return field
        if isinstance(field, InstrumentedAttribute):
            return field.key
        if isinstance(field, Column):
            return field.key
        msg = f"{type(field)} columns are not supported in mock repositories (in-memory filtering)"
        raise RepositoryError(msg)

    @staticmethod
    def apply_limit_offset_pagination(result: List[ModelT], limit: int, offset: int) -> List[ModelT]:
        """Slice items using SQL LIMIT/OFFSET semantics (`result[offset : offset + limit]`)."""
        return result[offset : offset + limit]

    @classmethod
    def filter_in_collection(
        cls,
        result: List[ModelT],
        field_name: "Union[str, ColumnElement[Any], InstrumentedAttribute[Any]]",
        values: abc.Collection[Any],
    ) -> List[ModelT]:
        """Filter items whose field value is in `values` (returning `[]` when `values` is empty)."""
        if not values:
            return []
        field_str = cls.extract_field_name(field_name)
        relationship_filter = cls._relationship_collection_filter(result, field_str, values, negate=False)
        if relationship_filter is not None:
            return cls.filter_by_relationship(result, relationship_filter)
        return [item for item in result if cls.resolve_attr_value(item, field_str) in values]

    @classmethod
    def filter_not_in_collection(
        cls,
        result: List[ModelT],
        field_name: "Union[str, ColumnElement[Any], InstrumentedAttribute[Any]]",
        values: abc.Collection[Any],
    ) -> List[ModelT]:
        """Filter items whose field value is non-null and not in `values`."""
        if not values:
            return result
        field_str = cls.extract_field_name(field_name)
        relationship_filter = cls._relationship_collection_filter(result, field_str, values, negate=True)
        if relationship_filter is not None:
            return cls.filter_by_relationship(result, relationship_filter)
        return [
            item
            for item in result
            if (val := cls.resolve_attr_value(item, field_str)) is not None and val not in values
        ]

    @classmethod
    def filter_on_datetime_field(
        cls,
        result: List[ModelT],
        field_name: "Union[str, ColumnElement[Any], InstrumentedAttribute[Any]]",
        before: Optional[dt.datetime] = None,
        after: Optional[dt.datetime] = None,
        on_or_before: Optional[dt.datetime] = None,
        on_or_after: Optional[dt.datetime] = None,
    ) -> List[ModelT]:
        """Filter items by conjunctive (`AND`) datetime range bounds."""
        if before is None and after is None and on_or_before is None and on_or_after is None:
            return result
        field_str = cls.extract_field_name(field_name)
        result_: List[ModelT] = []
        for item in result:
            attr: Optional[dt.datetime] = cls.resolve_attr_value(item, field_str)
            if attr is None:
                continue
            if before is not None and attr >= before:
                continue
            if after is not None and attr <= after:
                continue
            if on_or_before is not None and attr > on_or_before:
                continue
            if on_or_after is not None and attr < on_or_after:
                continue
            result_.append(item)
        return result_

    @classmethod
    def filter_by_like(
        cls,
        result: List[ModelT],
        field_name: Union[str, set[str]],
        value: str,
        ignore_case: bool,
        escape_wildcards: bool = False,
    ) -> List[ModelT]:
        """Filter items matching a SQL LIKE substring pattern across one or more fields (`OR` semantics)."""
        pattern = cls._build_search_regex(value, ignore_case=ignore_case, escape_wildcards=escape_wildcards)
        fields = {field_name} if isinstance(field_name, str) else field_name
        return [
            item
            for item in result
            if any(
                isinstance(attr_val := cls.resolve_attr_value(item, field), str) and bool(pattern.match(attr_val))
                for field in fields
            )
        ]

    @classmethod
    def filter_by_not_like(
        cls,
        result: List[ModelT],
        field_name: Union[str, set[str]],
        value: str,
        ignore_case: bool,
        escape_wildcards: bool = False,
    ) -> List[ModelT]:
        """Exclude items matching a SQL LIKE substring pattern or NULL across specified fields (`AND NOT` semantics)."""
        if not result:
            return []
        pattern = cls._build_search_regex(value, ignore_case=ignore_case, escape_wildcards=escape_wildcards)
        fields = {field_name} if isinstance(field_name, str) else field_name
        present_fields = [field for field in fields if hasattr(type(result[0]), field.split(".")[0])]
        if not present_fields:
            return result
        return [
            item
            for item in result
            if all(
                isinstance(attr_val := cls.resolve_attr_value(item, field), str) and not pattern.match(attr_val)
                for field in present_fields
            )
        ]

    @classmethod
    def filter_comparison(cls, result: List[ModelT], filter_: ComparisonFilter) -> List[ModelT]:
        """Evaluate a `ComparisonFilter` against `result`."""
        if filter_.operator not in VALID_OPERATORS:
            msg = f"Invalid operator '{filter_.operator}'. Must be one of: {', '.join(sorted(VALID_OPERATORS))}"
            raise ValueError(msg)
        field_str = cls.extract_field_name(filter_.field_name)
        op_name = filter_.operator
        target = filter_.value
        matched: List[ModelT] = []
        for item in result:
            val = cls.resolve_attr_value(item, field_str)
            if cls._eval_comparison_op(val, op_name, target):
                matched.append(item)
        return matched

    @classmethod
    def filter_boolean(cls, result: List[ModelT], filter_: BooleanFilter) -> List[ModelT]:
        """Evaluate a `BooleanFilter` against `result`."""
        if filter_.value is None:
            return result
        field_str = cls.extract_field_name(filter_.field_name)
        return [item for item in result if cls.resolve_attr_value(item, field_str) == filter_.value]

    @classmethod
    def filter_null(cls, result: List[ModelT], filter_: NullFilter) -> List[ModelT]:
        """Evaluate a `NullFilter` (`IS NULL`) against `result`."""
        field_str = cls.extract_field_name(filter_.field_name)
        return [item for item in result if cls.resolve_attr_value(item, field_str) is None]

    @classmethod
    def filter_not_null(cls, result: List[ModelT], filter_: NotNullFilter) -> List[ModelT]:
        """Evaluate a `NotNullFilter` (`IS NOT NULL`) against `result`."""
        field_str = cls.extract_field_name(filter_.field_name)
        return [item for item in result if cls.resolve_attr_value(item, field_str) is not None]

    @classmethod
    def filter_group(cls, result: List[ModelT], filter_: FilterGroup) -> List[ModelT]:
        """Evaluate a `FilterGroup` (`and_` / `or_`) recursively against `result`."""
        if not filter_.filters:
            return result
        is_or = filter_.logical_operator is or_ or getattr(filter_.logical_operator, "__name__", "") == "or_"
        if is_or:
            matched_ids: set[int] = set()
            for sub_filter in filter_.filters:
                sub_matches = cls.apply_filters(result, sub_filter, apply_pagination=False)
                for item in sub_matches:
                    matched_ids.add(id(item))
            return [item for item in result if id(item) in matched_ids]
        current = result
        for sub_filter in filter_.filters:
            current = cls.apply_filters(current, sub_filter, apply_pagination=False)
        return current

    @classmethod
    def filter_multi(cls, result: List[ModelT], filter_: MultiFilter) -> List[ModelT]:
        """Evaluate a `MultiFilter` dictionary tree against `result`."""
        current = result
        for group in filter_._build_root_groups():  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
            current = cls.filter_group(current, group)
        return current

    @classmethod
    def filter_exists(cls, result: List[ModelT], filter_: Union[ExistsFilter, NotExistsFilter]) -> List[ModelT]:
        """Evaluate an `ExistsFilter` or `NotExistsFilter` against `result`."""
        negate = isinstance(filter_, NotExistsFilter)
        if not filter_.values:
            return result if negate else []
        is_and = filter_.operator == "and"
        matched: List[ModelT] = []
        for item in result:
            outcomes = [cls.evaluate_sql_expression(item, expr) is True for expr in filter_.values]
            exists_match = all(outcomes) if is_and else any(outcomes)
            if (not exists_match) if negate else exists_match:
                matched.append(item)
        return matched

    @classmethod
    def evaluate_sql_expression(cls, item: Any, expr: Any) -> Any:
        """Evaluate a SQLAlchemy `ColumnElement` AST expression against an in-memory model instance."""
        if isinstance(expr, Grouping):
            return cls.evaluate_sql_expression(item, expr.element)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType]
        if isinstance(expr, True_):
            return True
        if isinstance(expr, False_):
            return False
        if isinstance(expr, Null):
            return None
        if isinstance(expr, BindParameter):
            return expr.value  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
        if isinstance(expr, BooleanClauseList):
            outcomes = [cls.evaluate_sql_expression(item, clause) for clause in expr.clauses]
            if expr.operator is sql_op.or_:
                if any(outcome is True for outcome in outcomes):
                    return True
                return None if any(outcome is None for outcome in outcomes) else False
            if any(outcome is False for outcome in outcomes):
                return False
            return None if any(outcome is None for outcome in outcomes) else True
        if isinstance(expr, (ClauseList, ExpressionClauseList)):
            return tuple(cls.evaluate_sql_expression(item, clause) for clause in expr.clauses)
        if isinstance(expr, UnaryExpression):
            inner = cls.evaluate_sql_expression(item, expr.element)
            if expr.operator in (sql_op.inv, sql_op.is_false):
                return None if inner is None else not bool(inner)
            if expr.operator is sql_op.is_true:
                return False if inner is None else bool(inner)
            msg = "Unary expressions are not supported in mock repositories (in-memory filtering)"
            raise RepositoryError(msg)
        if isinstance(expr, InstrumentedAttribute):
            return getattr(item, expr.key, None)
        if isinstance(expr, Column):
            return getattr(item, expr.key, None)
        if isinstance(expr, BinaryExpression):
            left = cls.evaluate_sql_expression(item, expr.left)
            right = cls.evaluate_sql_expression(item, expr.right)
            return cls._eval_binary_operator(left, right, expr.operator, escape=expr.modifiers.get("escape"))
        if isinstance(expr, ColumnElement):
            key = getattr(expr, "key", None) or getattr(expr, "name", None)  # pyright: ignore[reportUnknownArgumentType]
            if isinstance(key, str) and hasattr(item, key):
                return getattr(item, key)
        msg = f"{type(expr)} expressions are not supported in mock repositories (in-memory filtering)"  # pyright: ignore[reportUnknownArgumentType]
        raise RepositoryError(msg)

    @classmethod
    def order_by(
        cls,
        result: List[ModelT],
        field_name: "Union[str, ColumnElement[Any], InstrumentedAttribute[Any]]",
        sort_desc: bool = False,
        nulls: Optional[Literal["first", "last"]] = None,
    ) -> List[ModelT]:
        """Sort `result` by `field_name` with optional `nulls` placement (`first` or `last`)."""
        attribute = cls.extract_field_name(field_name)
        missing = [item for item in result if cls.resolve_attr_value(item, attribute) is None]
        present = sorted(
            (item for item in result if cls.resolve_attr_value(item, attribute) is not None),
            key=lambda item: cls.resolve_attr_value(item, attribute),
            reverse=sort_desc,
        )
        if nulls == "first":
            return [*missing, *present]
        if nulls == "last":
            return [*present, *missing]
        return [*present, *missing] if sort_desc else [*missing, *present]

    @classmethod
    def apply_filters(
        cls,
        result: List[ModelT],
        *filters: Union[StatementFilter, ColumnElement[bool]],
        apply_pagination: bool = True,
        model: Optional[type[Any]] = None,
    ) -> List[ModelT]:
        """Apply `StatementFilter` instances and SQLAlchemy boolean expressions to `result`."""
        order_filters: List[OrderByFilter] = []
        pagination_filters: List[LimitOffsetFilter] = []
        cursor_filter: Optional[CursorFilter] = None
        from advanced_alchemy.repository._util import (
            _expand_filtersets,  # pyright: ignore[reportPrivateUsage]
            order_cursor_filter_last,
        )

        for filter_ in order_cursor_filter_last(_expand_filtersets(filters)):
            if isinstance(filter_, CursorFilter):
                if apply_pagination:
                    cursor_filter = filter_
            elif isinstance(filter_, LimitOffsetFilter):
                if apply_pagination:
                    pagination_filters.append(filter_)
            elif isinstance(filter_, OrderByFilter):
                order_filters.append(filter_)
            else:
                result = cls._apply_statement_filter(result, filter_)
        for order_filter in reversed(order_filters):
            result = cls._apply_statement_filter(result, order_filter)
        for pag in pagination_filters:
            result = cls.apply_limit_offset_pagination(result, pag.limit, pag.offset)
        if cursor_filter is not None:
            result = cls._apply_cursor_pagination(result, cursor_filter, model)
        return result

    @classmethod
    def paginate_items(
        cls,
        result: List[ModelT],
        *filters: Union[StatementFilter, ColumnElement[bool]],
        model: Optional[type[Any]] = None,
    ) -> List[ModelT]:
        """Apply only pagination filters from `filters` to `result`."""
        from advanced_alchemy.repository._util import _expand_filtersets  # pyright: ignore[reportPrivateUsage]

        for filter_ in _expand_filtersets(filters):
            if isinstance(filter_, LimitOffsetFilter):
                result = cls.apply_limit_offset_pagination(result, filter_.limit, filter_.offset)
            elif isinstance(filter_, CursorFilter):
                result = cls._apply_cursor_pagination(result, filter_, model)
        return result

    @staticmethod
    def filter_by_kwargs(
        result: Iterable[ModelT],
        kwargs: dict[str, Any],
    ) -> List[ModelT]:
        """Filter `result` by exact attribute equality for all key/value pairs in `kwargs`."""
        try:
            return [item for item in result if all(getattr(item, field) == value for field, value in kwargs.items())]
        except AttributeError as error:
            raise RepositoryError from error

    @staticmethod
    def _apply_cursor_pagination(
        result: List[ModelT], cursor_filter: CursorFilter, model: Optional[type[Any]]
    ) -> List[ModelT]:
        resolved_model = model if model is not None else (type(result[0]) if result else None)
        if resolved_model is None:
            return result
        return cursor_filter.paginate_items(result, resolved_model)

    @classmethod
    def _apply_statement_filter(
        cls,
        result: List[ModelT],
        filter_: Union[StatementFilter, ColumnElement[bool]],
    ) -> List[ModelT]:
        if isinstance(filter_, BeforeAfterFilter):
            return cls.filter_on_datetime_field(
                result,
                field_name=filter_.field_name,
                before=filter_.before,
                after=filter_.after,
            )
        if isinstance(filter_, OnBeforeAfterFilter):
            return cls.filter_on_datetime_field(
                result,
                field_name=filter_.field_name,
                on_or_before=filter_.on_or_before,
                on_or_after=filter_.on_or_after,
            )
        if isinstance(filter_, NotInCollectionFilter):
            values: Optional[abc.Collection[Any]] = filter_.values  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
            if values is None:
                return result
            return cls.filter_not_in_collection(result, filter_.field_name, values)  # pyright: ignore[reportUnknownArgumentType]
        if isinstance(filter_, InCollectionFilter):
            in_values: Optional[abc.Collection[Any]] = filter_.values  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
            if in_values is None:
                return result
            return cls.filter_in_collection(result, filter_.field_name, in_values)  # pyright: ignore[reportUnknownArgumentType]
        if isinstance(filter_, OrderByFilter):
            return cls.order_by(
                result,
                filter_.field_name,
                sort_desc=filter_.sort_order == "desc",
                nulls=filter_.nulls,
            )
        if isinstance(filter_, NotInSearchFilter):
            return cls.filter_by_not_like(
                result,
                {cls.extract_field_name(field) for field in filter_.normalized_field_names},
                value=filter_.value,
                ignore_case=bool(filter_.ignore_case),
                escape_wildcards=filter_.escape_wildcards,
            )
        if isinstance(filter_, SearchFilter):
            return cls.filter_by_like(
                result,
                {cls.extract_field_name(field) for field in filter_.normalized_field_names},
                value=filter_.value,
                ignore_case=bool(filter_.ignore_case),
                escape_wildcards=filter_.escape_wildcards,
            )
        if isinstance(filter_, ComparisonFilter):
            return cls.filter_comparison(result, filter_)
        if isinstance(filter_, BooleanFilter):
            return cls.filter_boolean(result, filter_)
        if isinstance(filter_, NullFilter):
            return cls.filter_null(result, filter_)
        if isinstance(filter_, NotNullFilter):
            return cls.filter_not_null(result, filter_)
        if isinstance(filter_, FilterGroup):
            return cls.filter_group(result, filter_)
        if isinstance(filter_, RelationshipFilter):
            return cls.filter_by_relationship(result, filter_)
        if isinstance(filter_, MultiFilter):
            return cls.filter_multi(result, filter_)
        if isinstance(filter_, (ExistsFilter, NotExistsFilter)):
            return cls.filter_exists(result, filter_)
        if isinstance(filter_, ColumnElement):
            return [item for item in result if cls.evaluate_sql_expression(item, filter_) is True]
        msg = f"Unexpected filter: {filter_}"
        raise RepositoryError(msg)

    @classmethod
    @functools.lru_cache(maxsize=256)
    def _build_search_regex(
        cls,
        value: str,
        *,
        ignore_case: bool = False,
        escape_wildcards: bool = False,
    ) -> re.Pattern[str]:
        if escape_wildcards:
            flags = re.IGNORECASE | re.DOTALL if ignore_case else re.DOTALL
            return re.compile(rf"^.*{re.escape(value)}.*$", flags)
        return cls._like_to_regex(f"%{value}%", ignore_case=ignore_case)

    @staticmethod
    @functools.lru_cache(maxsize=256)
    def _like_to_regex(pattern_str: str, ignore_case: bool = False, escape: Optional[str] = None) -> re.Pattern[str]:
        parts: List[str] = ["^"]
        characters = iter(pattern_str)
        for ch in characters:
            if escape is not None and ch == escape:
                escaped = next(characters, None)
                parts.append(re.escape(escaped) if escaped is not None else "(?!)")
            elif ch == "%":
                parts.append(".*")
            elif ch == "_":
                parts.append(".")
            else:
                parts.append(re.escape(ch))
        parts.append("$")
        flags = re.IGNORECASE | re.DOTALL if ignore_case else re.DOTALL
        return re.compile("".join(parts), flags)

    _COMPARISON_VALUE_OPS: dict[str, Callable[[Any, Any], bool]] = {
        "gt": lambda val, target: bool(val > target),
        "ge": lambda val, target: bool(val >= target),
        "lt": lambda val, target: bool(val < target),
        "le": lambda val, target: bool(val <= target),
        "in": lambda val, target: bool(val in target),
        "notin": lambda val, target: bool(val not in target),
        "between": lambda val, target: bool(target[0] <= val <= target[1]),
    }

    @classmethod
    def _eval_string_comparison_op(cls, val: str, op_name: str, target: Any) -> bool:
        if op_name == "like":
            return bool(cls._like_to_regex(str(target), ignore_case=False).match(val))
        if op_name == "ilike":
            return bool(cls._like_to_regex(str(target), ignore_case=True).match(val))
        if op_name == "startswith":
            return val.startswith(str(target))
        if op_name == "istartswith":
            return val.lower().startswith(str(target).lower())
        if op_name == "endswith":
            return val.endswith(str(target))
        if op_name == "iendswith":
            return val.lower().endswith(str(target).lower())
        return False

    @classmethod
    def _eval_comparison_op(cls, val: Any, op_name: str, target: Any) -> bool:
        if target is None and op_name in {"eq", "ne"}:
            return (val is None) if op_name == "eq" else (val is not None)
        if val is None:
            return False
        if op_name == "eq":
            return bool(val == target)
        if op_name == "ne":
            return bool(val != target)
        value_op = cls._COMPARISON_VALUE_OPS.get(op_name)
        if value_op is not None:
            return value_op(val, target)
        if op_name == "dateeq":
            val_date = val.date() if isinstance(val, dt.datetime) else val
            target_date = target.date() if isinstance(target, dt.datetime) else target
            return bool(val_date == target_date)
        if isinstance(val, str):
            return cls._eval_string_comparison_op(val, op_name, target)
        return False

    _BINARY_ORDER_OPS: dict[Any, Callable[[Any, Any], bool]] = {
        sql_op.gt: lambda left, right: bool(left > right),
        sql_op.ge: lambda left, right: bool(left >= right),
        sql_op.lt: lambda left, right: bool(left < right),
        sql_op.le: lambda left, right: bool(left <= right),
    }

    @staticmethod
    def _eval_equality_value(left: Any, right: Any) -> bool:
        return bool(compare_values(left, right) if not isinstance(left, (int, str, float, bool)) else left == right)

    @classmethod
    def _eval_null_aware_binary_op(cls, left: Any, right: Any, operator: Any) -> tuple[bool, Optional[bool]]:
        if operator is sql_op.is_:
            if right is None:
                return True, left is None
            return True, False if left is None else cls._eval_equality_value(left, right)
        if operator is sql_op.is_not:
            if right is None:
                return True, left is not None
            return True, True if left is None else not cls._eval_equality_value(left, right)
        if operator is sql_op.eq:
            return True, None if (left is None or right is None) else cls._eval_equality_value(left, right)
        if operator is sql_op.ne:
            return True, None if (left is None or right is None) else not cls._eval_equality_value(left, right)
        if operator is sql_op.in_op:
            if right is None or not right:
                return True, False
            if left is None:
                return True, None
            return True, True if left in right else (None if None in right else False)
        if operator is sql_op.notin_op:
            if right is None or not right:
                return True, True
            if left is None:
                return True, None
            return True, False if left in right else (None if None in right else True)
        return False, None

    @classmethod
    def _eval_string_binary_op(
        cls, left: Any, right_str: str, operator: Any, escape: Optional[str] = None
    ) -> Optional[bool]:
        if operator is sql_op.like_op:
            return isinstance(left, str) and bool(
                cls._like_to_regex(right_str, ignore_case=False, escape=escape).match(left)
            )
        if operator is sql_op.ilike_op:
            return isinstance(left, str) and bool(
                cls._like_to_regex(right_str, ignore_case=True, escape=escape).match(left)
            )
        if operator is sql_op.not_like_op:
            return isinstance(left, str) and not bool(
                cls._like_to_regex(right_str, ignore_case=False, escape=escape).match(left)
            )
        if operator is sql_op.not_ilike_op:
            return isinstance(left, str) and not bool(
                cls._like_to_regex(right_str, ignore_case=True, escape=escape).match(left)
            )
        if operator is sql_op.startswith_op:
            return isinstance(left, str) and bool(cls._like_to_regex(f"{right_str}%", escape=escape).match(left))
        if operator is sql_op.endswith_op:
            return isinstance(left, str) and bool(cls._like_to_regex(f"%{right_str}", escape=escape).match(left))
        if operator is sql_op.contains_op:
            return isinstance(left, str) and bool(cls._like_to_regex(f"%{right_str}%", escape=escape).match(left))
        return None

    @classmethod
    def _eval_binary_operator(cls, left: Any, right: Any, operator: Any, escape: Optional[str] = None) -> Any:
        handled, null_aware_result = cls._eval_null_aware_binary_op(left, right, operator)
        if handled:
            return null_aware_result
        if left is None or right is None:
            return None
        order_op = cls._BINARY_ORDER_OPS.get(operator)
        if order_op is not None:
            return order_op(left, right)
        if operator is sql_op.between_op and isinstance(right, tuple):
            right_tuple: tuple[Any, ...] = right  # pyright: ignore[reportUnknownVariableType]
            if len(right_tuple) > 1:
                if right_tuple[0] is None or right_tuple[1] is None:
                    return None
                return bool(right_tuple[0] <= left <= right_tuple[1])
        string_result = cls._eval_string_binary_op(left, str(cast("Any", right)), operator, escape=escape)
        if string_result is not None:
            return string_result
        try:
            return operator(left, right)
        except Exception as error:
            msg = f"{operator} expressions are not supported in mock repositories (in-memory filtering)"
            raise RepositoryError(msg) from error

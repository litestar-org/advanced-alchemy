"""Common base classes for SQLAlchemy declarative models."""

import datetime as dt
import re
import sys
import threading
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, ClassVar, Final, Optional, Protocol, Union, cast, runtime_checkable
from uuid import UUID
from weakref import WeakKeyDictionary

from sqlalchemy import Date, MetaData, String
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapper,
    class_mapper,
    declared_attr,
)
from sqlalchemy.orm import (
    registry as SQLAlchemyRegistry,  # noqa: N812
)
from sqlalchemy.orm.attributes import instance_state
from sqlalchemy.orm.decl_base import (
    _TableArgsType as TableArgsType,  # pyright: ignore[reportPrivateUsage]
)
from sqlalchemy.orm.exc import UnmappedInstanceError
from sqlalchemy.orm.state import InstanceState
from sqlalchemy.types import TypeEngine
from typing_extensions import Self, TypeVar

from advanced_alchemy.mixins import (
    AuditColumns,
    BigIntPrimaryKey,
    IdentityPrimaryKey,
    NanoIDPrimaryKey,
    UUIDPrimaryKey,
    UUIDv6PrimaryKey,
    UUIDv7PrimaryKey,
)
from advanced_alchemy.types import GUID, DateTimeUTC, FileObject, FileObjectList, JsonB, StoredObject

if TYPE_CHECKING:
    from sqlalchemy.sql import FromClause
    from sqlalchemy.sql.schema import (
        _NamingSchemaParameter as NamingSchemaParameter,  # pyright: ignore[reportPrivateUsage]
    )


__all__ = (
    "AdvancedDeclarativeBase",
    "BasicAttributes",
    "BigIntAuditBase",
    "BigIntBase",
    "BigIntBaseT",
    "CommonTableAttributes",
    "DefaultBase",
    "IdentityAuditBase",
    "IdentityBase",
    "IdentityBaseT",
    "ModelProtocol",
    "NanoIDAuditBase",
    "NanoIDBase",
    "NanoIDBaseT",
    "SQLQuery",
    "TableArgsType",
    "UUIDAuditBase",
    "UUIDBase",
    "UUIDBaseT",
    "UUIDv6AuditBase",
    "UUIDv6Base",
    "UUIDv6BaseT",
    "UUIDv7AuditBase",
    "UUIDv7Base",
    "UUIDv7BaseT",
    "convention",
    "create_registry",
    "merge_table_arguments",
    "metadata_registry",
    "model_to_dict",
    "orm_registry",
    "table_name_regexp",
)


UUIDBaseT = TypeVar("UUIDBaseT", bound="UUIDBase")
"""Type variable for :class:`UUIDBase`."""
BigIntBaseT = TypeVar("BigIntBaseT", bound="BigIntBase")
"""Type variable for :class:`BigIntBase`."""
IdentityBaseT = TypeVar("IdentityBaseT", bound="IdentityBase")
"""Type variable for :class:`IdentityBase`."""
UUIDv6BaseT = TypeVar("UUIDv6BaseT", bound="UUIDv6Base")
"""Type variable for :class:`UUIDv6Base`."""
UUIDv7BaseT = TypeVar("UUIDv7BaseT", bound="UUIDv7Base")
"""Type variable for :class:`UUIDv7Base`."""
NanoIDBaseT = TypeVar("NanoIDBaseT", bound="NanoIDBase")
"""Type variable for :class:`NanoIDBase`."""

convention: "NamingSchemaParameter" = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
"""Templates for automated constraint name generation."""
table_name_regexp = re.compile(r"((?<=[a-z0-9])[A-Z]|(?!^)[A-Z](?=[a-z]))")
"""Regular expression for table name"""


def merge_table_arguments(cls: type[DeclarativeBase], table_args: Optional[TableArgsType] = None) -> TableArgsType:
    """Merge Table Arguments.

    This function helps merge table arguments when using mixins that include their own table args,
    making it easier to append additional information such as comments or constraints to the model.

    Args:
        cls: The model that will get the table args.
        table_args: Additional information to add to table_args.

    Returns:
        :class:`TableArgsType`: Merged table arguments.
    """
    args: list[Any] = []
    kwargs: dict[str, Any] = {}

    mixin_table_args = (getattr(super(base_cls, cls), "__table_args__", None) for base_cls in cls.__bases__)  # pyright: ignore[reportUnknownParameter,reportUnknownArgumentType,reportArgumentType]

    for arg_to_merge in (*mixin_table_args, table_args):
        if arg_to_merge:
            if isinstance(arg_to_merge, tuple):
                last_positional_arg = arg_to_merge[-1]  # pyright: ignore[reportUnknownVariableType]
                args.extend(arg_to_merge[:-1])  # pyright: ignore[reportUnknownArgumentType]
                if isinstance(last_positional_arg, dict):
                    kwargs.update(last_positional_arg)  # pyright: ignore[reportUnknownArgumentType]
                else:
                    args.append(last_positional_arg)
            else:
                kwargs.update(arg_to_merge)  # pyright: ignore

    if args:
        if kwargs:
            return (*args, kwargs)
        return tuple(args)
    return kwargs


@runtime_checkable
class ModelProtocol(Protocol):
    """The base SQLAlchemy model protocol.

    Defines the minimal contract for a SQLAlchemy-mapped model. Any class with
    a mapper and table (including SQLModel ``table=True`` models) satisfies this protocol.

    Attributes:
        __table__: The table associated with the model.
        __mapper__: The mapper for the model.
    """

    if TYPE_CHECKING:
        __table__: ClassVar[FromClause]
        __mapper__: ClassVar[Mapper[Any]]


_DEFAULT_EXCLUDED_FIELDS: Final[frozenset[str]] = frozenset({"sa_orm_sentinel", "_sentinel"})
_MODEL_COLUMN_KEYS_CACHE: "WeakKeyDictionary[Mapper[Any], tuple[tuple[int, int, int], tuple[str, ...]]]" = (
    WeakKeyDictionary()
)
_MODEL_COLUMN_KEYS_LOCK = threading.Lock()


def _get_instance_state(instance: Any, *, raiseerr: bool = False) -> "Optional[InstanceState[Any]]":
    """Return SQLAlchemy's ``InstanceState`` without MRO inspection overhead."""
    try:
        state = instance_state(instance)
    except (AttributeError, UnmappedInstanceError):
        state = None
    if isinstance(state, InstanceState):
        return state
    return cast("Optional[InstanceState[Any]]", sa_inspect(instance, raiseerr=raiseerr))


def _mapper_cache_signature(mapper: Mapper[Any]) -> tuple[int, int, int]:
    """Return a structural signature capturing columns and properties without configuring mappers."""
    return (len(mapper.columns), int(mapper.configured), len(mapper._props))  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]


def _get_model_column_keys(mapper: Mapper[Any]) -> "tuple[str, ...]":
    """Return weak-cached non-excluded mapped column keys for ``mapper``."""
    signature = _mapper_cache_signature(mapper)
    with _MODEL_COLUMN_KEYS_LOCK:
        cached = _MODEL_COLUMN_KEYS_CACHE.get(mapper)
        if cached is not None and cached[0] == signature:
            return cached[1]
        keys = tuple(field for field in mapper.columns.keys() if field not in _DEFAULT_EXCLUDED_FIELDS)  # noqa: SIM118
        _MODEL_COLUMN_KEYS_CACHE[mapper] = (signature, keys)
        return keys


def model_to_dict(instance: "ModelProtocol", exclude: Optional[set[str]] = None) -> dict[str, Any]:
    """Convert a mapped model instance to a dictionary.

    Works with any SQLAlchemy-mapped model, including:
    - Advanced Alchemy models (delegates to ``to_dict()``)
    - SQLModel ``table=True`` models (uses mapper-based column iteration)
    - Any other mapped class

    Args:
        instance: A SQLAlchemy-mapped model instance.
        exclude: Optional set of field names to exclude from the output.

    Returns:
        A dictionary of column names to values.
    """
    to_dict_fn = getattr(instance, "to_dict", None)
    if to_dict_fn is not None and callable(to_dict_fn):
        return to_dict_fn(exclude=exclude)  # type: ignore[no-any-return]

    ins = _get_instance_state(instance)
    unloaded = ins.unloaded if ins is not None and hasattr(ins, "unloaded") else ()
    mapper = ins.mapper if ins is not None else class_mapper(type(instance))
    keys = _get_model_column_keys(mapper)
    if not unloaded and not exclude:
        return {field: getattr(instance, field) for field in keys}
    return {
        field: getattr(instance, field)
        for field in keys
        if field not in unloaded and (not exclude or field not in exclude)
    }


class BasicAttributes:
    """Basic attributes for SQLAlchemy tables and queries.

    Provides a method to convert the model to a dictionary representation.

    Methods:
        to_dict: Converts the model to a dictionary, excluding specified fields. :no-index:
    """

    if TYPE_CHECKING:
        __table__: ClassVar[FromClause]
        __mapper__: ClassVar[Mapper[Any]]

    def to_dict(self, exclude: Optional[set[str]] = None) -> dict[str, Any]:
        """Convert model to dictionary.

        Returns:
            Dict[str, Any]: A dict representation of the model
        """
        ins = _get_instance_state(self)
        unloaded = ins.unloaded if ins is not None and hasattr(ins, "unloaded") else ()
        keys = _get_model_column_keys(self.__mapper__)
        if not unloaded and not exclude:
            return {field: getattr(self, field) for field in keys}
        return {
            field: getattr(self, field)
            for field in keys
            if field not in unloaded and (not exclude or field not in exclude)
        }


class CommonTableAttributes(BasicAttributes):
    """Common attributes for SQLAlchemy tables.

    Inherits from :class:`BasicAttributes` and provides a mechanism to infer table names from class names
    while respecting SQLAlchemy's inheritance patterns.

    This mixin supports all three SQLAlchemy inheritance patterns:
    - **Single Table Inheritance (STI)**: Child classes automatically use parent's table
    - **Joined Table Inheritance (JTI)**: Child classes have their own tables with foreign keys
    - **Concrete Table Inheritance (CTI)**: Child classes have independent tables

    Attributes:
        __tablename__: The inferred table name, or ``None`` for Single Table Inheritance children.
    """

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Hook called when a subclass is created.

        This method intercepts class creation to correctly handle ``__tablename__`` for
        Single Table Inheritance (STI) hierarchies. When a parent class explicitly
        defines ``__tablename__``, subclasses would normally inherit that string value.
        For STI, child classes must have ``__tablename__`` resolve to ``None`` to indicate
        they share the parent's table. This hook enforces that rule.

        The detection logic identifies STI children by checking:
        1. Class doesn't explicitly define ``__tablename__`` in its own ``__dict__``
        2. AND doesn't have ``concrete=True`` (which would make it CTI)
        3. AND doesn't define ``polymorphic_on`` in its own ``__mapper_args__`` (which would make it a base)
        4. AND inherits from a parent that defines ``polymorphic_on`` in ``__mapper_args__`` (STI hierarchy)

        For intermediate classes without ``polymorphic_identity`` but with a parent that has
        ``polymorphic_on``, SQLAlchemy can emit a warning. When an intermediate class should
        not be instantiated, set ``polymorphic_abstract=True`` in ``__mapper_args__`` or mark it
        with ``__abstract__ = True``.

        This allows both usage patterns:
        1. Auto-generated names (don't set ``__tablename__`` on parent)
        2. Explicit names (set ``__tablename__`` on parent, STI still works)
        """
        if "__tablename__" in cls.__dict__:
            super().__init_subclass__(**kwargs)
            return

        cls_dict = cast("Mapping[str, Any]", cls.__dict__)
        own_mapper_args = cls_dict.get("__mapper_args__")
        own_mapper_args_dict = cast("dict[str, Any]", own_mapper_args) if isinstance(own_mapper_args, dict) else {}

        if own_mapper_args_dict.get("concrete", False):
            super().__init_subclass__(**kwargs)
            return

        if "polymorphic_on" in own_mapper_args_dict:
            super().__init_subclass__(**kwargs)
            return

        for parent in cls.__mro__[1:]:
            parent_mapper_args = getattr(parent, "__mapper_args__", None)
            if isinstance(parent_mapper_args, dict) and "polymorphic_on" in parent_mapper_args:
                cls.__tablename__ = None  # type: ignore[misc]
                break

        super().__init_subclass__(**kwargs)

    if TYPE_CHECKING:
        __tablename__: Optional[str]
    else:

        @declared_attr.directive
        @classmethod
        def __tablename__(cls) -> Optional[str]:
            """Generate table name automatically for base models.

            This is called for models that do not have an explicit ``__tablename__``.
            For STI child models, ``__init_subclass__`` will have already set
            ``__tablename__ = None``, so this function returns ``None`` to indicate
            the child should use the parent's table.

            The generation logic:
            1. If class explicitly defines ``__tablename__`` in its ``__dict__``, use that
            2. Otherwise, generate from class name using snake_case conversion

            Returns:
                str | None: Table name generated from class name in snake_case, or None for STI children.

            Example:
                Single Table Inheritance (both patterns work)::

                    # Pattern 1: Auto-generated table name (recommended)
                    class Employee(UUIDBase):
                        # __tablename__ auto-generated as "employee"
                        type: Mapped[str]
                        __mapper_args__ = {
                            "polymorphic_on": "type",
                            "polymorphic_identity": "employee",
                        }


                    class Manager(Employee):
                        # __tablename__ = None (set by __init_subclass__)
                        department: Mapped[str | None]
                        __mapper_args__ = {"polymorphic_identity": "manager"}


                    # Pattern 2: Explicit table name on parent
                    class Employee(UUIDBase):
                        __tablename__ = "custom_employee"  # Explicit!
                        type: Mapped[str]
                        __mapper_args__ = {
                            "polymorphic_on": "type",
                            "polymorphic_identity": "employee",
                        }


                    class Manager(Employee):
                        # __tablename__ = None (set by __init_subclass__)
                        # Still uses parent's "custom_employee" table
                        department: Mapped[str | None]
                        __mapper_args__ = {"polymorphic_identity": "manager"}

                Joined Table Inheritance::

                    class Employee(UUIDBase):
                        __tablename__ = "employee"
                        type: Mapped[str]
                        __mapper_args__ = {"polymorphic_on": "type"}


                    class Manager(Employee):
                        __tablename__ = "manager"  # Explicit - has own table
                        id: Mapped[int] = mapped_column(
                            ForeignKey("employee.id"), primary_key=True
                        )
                        department: Mapped[str]
                        __mapper_args__ = {"polymorphic_identity": "manager"}

                Concrete Table Inheritance::

                    class Employee(UUIDBase):
                        __tablename__ = "employee"
                        id: Mapped[int] = mapped_column(primary_key=True)


                    class Manager(Employee):
                        __tablename__ = "manager"  # Independent table
                        __mapper_args__ = {"concrete": True}
            """
            cls_dict = cast("Mapping[str, Any]", cls.__dict__)
            if "__tablename__" in cls_dict:
                return cast("Optional[str]", cls_dict["__tablename__"])

            mapper_args = getattr(cls, "__mapper_args__", {})
            mapper_args_dict = cast("dict[str, Any]", mapper_args) if isinstance(mapper_args, dict) else {}
            if mapper_args_dict.get("concrete", False) or "polymorphic_on" in mapper_args_dict:
                return table_name_regexp.sub(r"_\1", cls.__name__).lower()

            for parent in cls.__mro__[1:]:
                parent_mapper_args = getattr(parent, "__mapper_args__", None)
                if isinstance(parent_mapper_args, dict) and "polymorphic_on" in parent_mapper_args:
                    return None

            return table_name_regexp.sub(r"_\1", cls.__name__).lower()


def _get_pydantic_type_annotation_map() -> "dict[Any, Union[type[TypeEngine[Any]], TypeEngine[Any]]]":
    """Return SQLAlchemy column type mappings for installed Pydantic types."""
    from pydantic import AnyHttpUrl, AnyUrl, EmailStr, IPvAnyAddress, IPvAnyInterface, IPvAnyNetwork, Json

    return {
        EmailStr: String,
        AnyUrl: String,
        AnyHttpUrl: String,
        Json: JsonB,
        IPvAnyAddress: String,
        IPvAnyInterface: String,
        IPvAnyNetwork: String,
    }


class _LazyTypeAnnotationRegistry(SQLAlchemyRegistry):
    """SQLAlchemy registry that registers Pydantic annotations once Pydantic is loaded."""

    def __init__(
        self,
        *,
        metadata: "Optional[MetaData]" = None,
        type_annotation_map: "Optional[dict[Any, Union[type[TypeEngine[Any]], TypeEngine[Any]]]]" = None,
        pydantic_types_loaded: bool = False,
    ) -> None:
        self._pydantic_types_loaded = pydantic_types_loaded
        self._pydantic_types_lock = threading.RLock()
        self._type_annotation_map: Any = {}
        super().__init__(metadata=metadata, type_annotation_map=type_annotation_map)

    @property
    def type_annotation_map(self) -> Any:  # type: ignore[override]  # pyright: ignore[reportIncompatibleVariableOverride]
        if not self._pydantic_types_loaded and sys.modules.get("pydantic") is not None:
            self._load_pydantic_type_annotations()
        return self._type_annotation_map

    @type_annotation_map.setter
    def type_annotation_map(self, value: Any) -> None:  # pyright: ignore[reportIncompatibleVariableOverride]
        self._type_annotation_map = value

    def _load_pydantic_type_annotations(self) -> None:
        with self._pydantic_types_lock:
            if self._pydantic_types_loaded:
                return
            try:
                pydantic_map = _get_pydantic_type_annotation_map()
            except ImportError:
                return
            missing = {key: value for key, value in pydantic_map.items() if key not in self._type_annotation_map}
            if missing:
                self._pydantic_types_loaded = True
                self.update_type_annotation_map(missing)
            else:
                self._pydantic_types_loaded = True

    def _resolve_type(
        self,
        python_type: Any,
        *args: Any,
        **kwargs: Any,
    ) -> "Optional[TypeEngine[Any]]":
        if not self._pydantic_types_loaded and sys.modules.get("pydantic") is not None:
            self._load_pydantic_type_annotations()
        resolved: Any = super()._resolve_type(python_type, *args, **kwargs)  # pyright: ignore[reportPrivateUsage]
        return cast("Optional[TypeEngine[Any]]", resolved)


def create_registry(
    custom_annotation_map: Optional[dict[Any, Union[type[TypeEngine[Any]], TypeEngine[Any]]]] = None,
) -> SQLAlchemyRegistry:
    """Create a new SQLAlchemy registry.

    Args:
        custom_annotation_map: Custom type annotations to use for the registry.

    Returns:
        :class:`sqlalchemy.orm.registry`: A new SQLAlchemy registry with the specified type annotations.
    """
    import uuid as core_uuid

    meta = MetaData(naming_convention=convention)
    type_annotation_map: dict[Any, Union[type[TypeEngine[Any]], TypeEngine[Any]]] = {
        UUID: GUID,
        core_uuid.UUID: GUID,
        dt.datetime: DateTimeUTC,
        dt.date: Date,
        dict: JsonB,
        dict[str, Any]: JsonB,
        dict[str, str]: JsonB,
        FileObject: StoredObject,
        FileObjectList: StoredObject,
    }
    pydantic_loaded = False
    if sys.modules.get("pydantic") is not None:
        try:
            type_annotation_map.update(_get_pydantic_type_annotation_map())
        except ImportError:
            pass
        else:
            pydantic_loaded = True
    if custom_annotation_map is not None:
        type_annotation_map.update(custom_annotation_map)
    return _LazyTypeAnnotationRegistry(
        metadata=meta,
        type_annotation_map=type_annotation_map,
        pydantic_types_loaded=pydantic_loaded,
    )


orm_registry = create_registry()


class MetadataRegistry:
    """A registry for metadata.

    Provides methods to get and set metadata for different bind keys.
    """

    _instance: Optional["MetadataRegistry"] = None
    _registry: dict[Union[str, None], MetaData] = {None: orm_registry.metadata}

    def __new__(cls) -> Self:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cast("Self", cls._instance)

    def get(self, bind_key: Optional[str] = None) -> MetaData:
        """Get the metadata for the given bind key.

        Args:
            bind_key: The bind key for the metadata.

        Returns:
            :class:`sqlalchemy.MetaData`: The metadata for the given bind key.
        """
        return self._registry.setdefault(bind_key, MetaData(naming_convention=convention))

    def set(self, bind_key: Optional[str], metadata: MetaData) -> None:
        """Set the metadata for the given bind key.

        Args:
            bind_key: The bind key for the metadata.
            metadata: The metadata to set.
        """
        self._registry[bind_key] = metadata

    def __iter__(self) -> Iterator[Union[str, None]]:
        return iter(self._registry)

    def __getitem__(self, bind_key: Union[str, None]) -> MetaData:
        return self._registry[bind_key]

    def __setitem__(self, bind_key: Union[str, None], metadata: MetaData) -> None:
        self._registry[bind_key] = metadata

    def __contains__(self, bind_key: Union[str, None]) -> bool:
        return bind_key in self._registry


metadata_registry = MetadataRegistry()


class AdvancedDeclarativeBase(DeclarativeBase):
    """A subclass of declarative base that allows for overriding of the registry.

    Inherits from :class:`sqlalchemy.orm.DeclarativeBase`.

    Attributes:
        registry: The registry for the declarative base.
        __metadata_registry__: The metadata registry.
        __bind_key__: The bind key for the metadata.
    """

    registry = orm_registry
    __abstract__ = True
    __metadata_registry__: MetadataRegistry = MetadataRegistry()
    __bind_key__: Optional[str] = None

    def __init_subclass__(cls, **kwargs: Any) -> None:
        bind_key = getattr(cls, "__bind_key__", None)
        if bind_key is not None:
            cls.metadata = cls.__metadata_registry__.get(bind_key)
        elif None not in cls.__metadata_registry__ and getattr(cls, "metadata", None) is not None:
            cls.__metadata_registry__[None] = cls.metadata
        super().__init_subclass__(**kwargs)


class UUIDBase(UUIDPrimaryKey, CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models with UUID v4 primary keys.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.UUIDPrimaryKey`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class UUIDAuditBase(CommonTableAttributes, UUIDPrimaryKey, AuditColumns, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for declarative models with UUID v4 primary keys and audit columns.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.UUIDPrimaryKey`
        :class:`advanced_alchemy.mixins.AuditColumns`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class UUIDv6Base(UUIDv6PrimaryKey, CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models with UUID v6 primary keys.

    .. seealso::
        :class:`advanced_alchemy.mixins.UUIDv6PrimaryKey`
        :class:`CommonTableAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class UUIDv6AuditBase(CommonTableAttributes, UUIDv6PrimaryKey, AuditColumns, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for declarative models with UUID v6 primary keys and audit columns.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.UUIDv6PrimaryKey`
        :class:`advanced_alchemy.mixins.AuditColumns`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class UUIDv7Base(UUIDv7PrimaryKey, CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models with UUID v7 primary keys.

    .. seealso::
        :class:`advanced_alchemy.mixins.UUIDv7PrimaryKey`
        :class:`CommonTableAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class UUIDv7AuditBase(CommonTableAttributes, UUIDv7PrimaryKey, AuditColumns, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for declarative models with UUID v7 primary keys and audit columns.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.UUIDv7PrimaryKey`
        :class:`advanced_alchemy.mixins.AuditColumns`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class NanoIDBase(NanoIDPrimaryKey, CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models with Nano ID primary keys.

    .. seealso::
        :class:`advanced_alchemy.mixins.NanoIDPrimaryKey`
        :class:`CommonTableAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class NanoIDAuditBase(CommonTableAttributes, NanoIDPrimaryKey, AuditColumns, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for declarative models with Nano ID primary keys and audit columns.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.NanoIDPrimaryKey`
        :class:`advanced_alchemy.mixins.AuditColumns`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class BigIntBase(BigIntPrimaryKey, CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models with BigInt primary keys.

    .. seealso::
        :class:`advanced_alchemy.mixins.BigIntPrimaryKey`
        :class:`CommonTableAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class BigIntAuditBase(CommonTableAttributes, BigIntPrimaryKey, AuditColumns, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for declarative models with BigInt primary keys and audit columns.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.BigIntPrimaryKey`
        :class:`advanced_alchemy.mixins.AuditColumns`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class IdentityBase(IdentityPrimaryKey, CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models with database IDENTITY primary keys.

    This model uses the database native IDENTITY feature for generating primary keys
    instead of using database sequences.

    .. seealso::
        :class:`advanced_alchemy.mixins.IdentityPrimaryKey`
        :class:`CommonTableAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class IdentityAuditBase(CommonTableAttributes, IdentityPrimaryKey, AuditColumns, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for declarative models with database IDENTITY primary keys and audit columns.

    This model uses the database native IDENTITY feature for generating primary keys
    instead of using database sequences.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`advanced_alchemy.mixins.IdentityPrimaryKey`
        :class:`advanced_alchemy.mixins.AuditColumns`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class DefaultBase(CommonTableAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy declarative models.  No primary key is added.

    .. seealso::
        :class:`CommonTableAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True


class SQLQuery(BasicAttributes, AdvancedDeclarativeBase, AsyncAttrs):
    """Base for all SQLAlchemy custom mapped objects.

    .. seealso::
        :class:`BasicAttributes`
        :class:`AdvancedDeclarativeBase`
        :class:`AsyncAttrs`
    """

    __abstract__ = True
    __allow_unmapped__ = True

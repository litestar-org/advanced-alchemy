# pyright: reportUnusedImport=false
from __future__ import annotations

import datetime as dt
import importlib
import os
import subprocess
import sys
import types
import uuid as uuid_module
import warnings
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Column, String, Table, create_engine, select
from sqlalchemy.dialects import mssql, oracle, postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedAsDataclass, Session, load_only, mapped_column
from sqlalchemy.schema import CreateTable

from advanced_alchemy.base import BasicAttributes, ModelProtocol, UUIDBase, create_registry, model_to_dict, orm_registry
from advanced_alchemy.mixins.sentinel import SentinelMixin
from advanced_alchemy.repository import SQLAlchemySyncRepository
from advanced_alchemy.types import JsonB
from advanced_alchemy.typing import MSGSPEC_INSTALLED

_MISSING = object()


def _reload_uuid_mixin(
    monkeypatch: pytest.MonkeyPatch,
    *,
    uuid_utils_installed: bool,
    fake_uuid_utils_compat: types.ModuleType | None = None,
    version_info: tuple[int, int, int, str, int] = (3, 14, 0, "final", 0),
) -> types.ModuleType:
    import advanced_alchemy.types as alchemy_types

    module_names = ("advanced_alchemy.mixins.uuid", "uuid_utils.compat", "uuid_utils")
    previous_modules = {name: sys.modules.get(name, _MISSING) for name in module_names}
    mixins_package = sys.modules.get("advanced_alchemy.mixins")
    previous_uuid_attr = getattr(mixins_package, "uuid", _MISSING) if mixins_package is not None else _MISSING

    monkeypatch.setattr(sys, "version_info", version_info)
    monkeypatch.setattr(alchemy_types, "UUID_UTILS_INSTALLED", object() if uuid_utils_installed else None)

    try:
        for name in module_names:
            sys.modules.pop(name, None)
        if mixins_package is not None and hasattr(mixins_package, "uuid"):
            delattr(mixins_package, "uuid")
        if fake_uuid_utils_compat is not None:
            fake_uuid_utils = types.ModuleType("uuid_utils")
            fake_uuid_utils.__path__ = []  # type: ignore[attr-defined]
            sys.modules["uuid_utils"] = fake_uuid_utils
            sys.modules["uuid_utils.compat"] = fake_uuid_utils_compat
        return importlib.import_module("advanced_alchemy.mixins.uuid")
    finally:
        for name, previous_module in previous_modules.items():
            if previous_module is _MISSING:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = cast(types.ModuleType, previous_module)
        if mixins_package is not None:
            if previous_uuid_attr is _MISSING:
                if hasattr(mixins_package, "uuid"):
                    delattr(mixins_package, "uuid")
            else:
                setattr(mixins_package, "uuid", previous_uuid_attr)


def test_deprecated_classes_functionality() -> None:
    """Test that mixins classes maintain have base functionality."""
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    from sqlalchemy import exc as sa_exc

    warnings.filterwarnings("ignore", category=sa_exc.SAWarning)

    from advanced_alchemy.mixins import (
        AuditColumns,
        NanoIDPrimaryKey,
        UUIDPrimaryKey,
        UUIDv6PrimaryKey,
        UUIDv7PrimaryKey,
    )

    uuidv7_pk = UUIDv7PrimaryKey()
    uuidv6_pk = UUIDv6PrimaryKey()
    uuid_pk = UUIDPrimaryKey()
    nanoid_pk = NanoIDPrimaryKey()
    audit = AuditColumns()

    assert hasattr(uuidv7_pk, "id")
    assert hasattr(uuidv7_pk, "_sentinel")
    assert hasattr(uuidv6_pk, "id")
    assert hasattr(uuidv6_pk, "_sentinel")
    assert hasattr(uuid_pk, "id")
    assert hasattr(uuid_pk, "_sentinel")
    assert hasattr(nanoid_pk, "id")
    assert hasattr(nanoid_pk, "_sentinel")
    assert hasattr(audit, "created_at")
    assert hasattr(audit, "updated_at")


def test_uuid_utils_generators_are_preferred_when_installed_on_python_314(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that installing uuid-utils keeps uuid generation on uuid-utils."""

    def native_uuid6() -> uuid_module.UUID:
        return uuid_module.uuid4()

    def native_uuid7() -> uuid_module.UUID:
        return uuid_module.uuid4()

    def uuid_utils_uuid4() -> uuid_module.UUID:
        return uuid_module.uuid4()

    def uuid_utils_uuid6() -> uuid_module.UUID:
        return uuid_module.uuid4()

    def uuid_utils_uuid7() -> uuid_module.UUID:
        return uuid_module.uuid4()

    monkeypatch.setattr(uuid_module, "uuid6", native_uuid6, raising=False)
    monkeypatch.setattr(uuid_module, "uuid7", native_uuid7, raising=False)

    fake_compat = types.ModuleType("uuid_utils.compat")
    fake_compat.uuid4 = uuid_utils_uuid4  # type: ignore[attr-defined]
    fake_compat.uuid6 = uuid_utils_uuid6  # type: ignore[attr-defined]
    fake_compat.uuid7 = uuid_utils_uuid7  # type: ignore[attr-defined]

    uuid_mixin = _reload_uuid_mixin(
        monkeypatch,
        uuid_utils_installed=True,
        fake_uuid_utils_compat=fake_compat,
    )

    assert uuid_mixin.uuid4 is uuid_utils_uuid4
    assert uuid_mixin.uuid6 is uuid_utils_uuid6
    assert uuid_mixin.uuid7 is uuid_utils_uuid7


def test_native_uuid_generators_are_used_on_python_314_without_uuid_utils(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that Python 3.14 native UUID generators are used without uuid-utils."""

    def native_uuid6() -> uuid_module.UUID:
        return uuid_module.uuid4()

    def native_uuid7() -> uuid_module.UUID:
        return uuid_module.uuid4()

    monkeypatch.setattr(uuid_module, "uuid6", native_uuid6, raising=False)
    monkeypatch.setattr(uuid_module, "uuid7", native_uuid7, raising=False)

    uuid_mixin = _reload_uuid_mixin(monkeypatch, uuid_utils_installed=False)

    assert uuid_mixin.uuid6 is native_uuid6
    assert uuid_mixin.uuid7 is native_uuid7


def test_uuid_generators_fall_back_to_uuid4_before_python_314_without_uuid_utils(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that UUID6/7 generators fall back to UUID4 before Python 3.14."""

    uuid_mixin = _reload_uuid_mixin(
        monkeypatch,
        uuid_utils_installed=False,
        version_info=(3, 13, 0, "final", 0),
    )

    assert uuid_mixin.uuid6 is uuid_mixin.uuid4
    assert uuid_mixin.uuid7 is uuid_mixin.uuid4


def test_identity_primary_key_generates_identity_ddl() -> None:
    """Test that IdentityPrimaryKey generates proper IDENTITY DDL for PostgreSQL."""
    from advanced_alchemy.base import BigIntBase
    from advanced_alchemy.mixins.bigint import IdentityPrimaryKey

    class TestMixin(IdentityPrimaryKey):
        pass

    class IdentityPrimaryKeyModel(TestMixin, BigIntBase):
        __tablename__ = "test_identity"

    # Get the CREATE TABLE statement
    create_stmt = CreateTable(cast(Table, IdentityPrimaryKeyModel.__table__))

    # Test with PostgreSQL dialect
    pg_ddl = str(create_stmt.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call,unused-ignore]

    # Should contain GENERATED BY DEFAULT AS IDENTITY
    assert "GENERATED BY DEFAULT AS IDENTITY" in pg_ddl
    assert "BIGSERIAL" not in pg_ddl.upper()
    assert "START WITH 1" in pg_ddl
    assert "INCREMENT BY 1" in pg_ddl


def test_identity_audit_base_generates_identity_ddl() -> None:
    """Test that IdentityAuditBase generates proper IDENTITY DDL for PostgreSQL."""
    from advanced_alchemy.base import IdentityAuditBase

    class IdentityAuditBaseModel(IdentityAuditBase):
        __tablename__ = "test_identity_audit"

    # Get the CREATE TABLE statement
    create_stmt = CreateTable(cast(Table, IdentityAuditBaseModel.__table__))

    # Test with PostgreSQL dialect
    pg_ddl = str(create_stmt.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call,unused-ignore]

    # Should contain GENERATED BY DEFAULT AS IDENTITY
    assert "GENERATED BY DEFAULT AS IDENTITY" in pg_ddl
    assert "BIGSERIAL" not in pg_ddl.upper()


def test_bigint_primary_key_still_uses_sequence() -> None:
    """Test that BigIntPrimaryKey still uses sequences as before."""
    from advanced_alchemy.base import BigIntBase
    from advanced_alchemy.mixins.bigint import BigIntPrimaryKey

    class TestMixin(BigIntPrimaryKey):
        pass

    class BigIntPrimaryKeyModel(TestMixin, BigIntBase):
        __tablename__ = "test_bigint"

    # Get the CREATE TABLE statement
    create_stmt = CreateTable(cast(Table, BigIntPrimaryKeyModel.__table__))

    # Test with PostgreSQL dialect
    pg_ddl = str(create_stmt.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call,unused-ignore]

    # BigIntPrimaryKey should use a Sequence (not IDENTITY)
    assert "GENERATED" not in pg_ddl
    assert "IDENTITY" not in pg_ddl.upper()
    # The sequence is defined on the column but rendered separately
    assert BigIntPrimaryKeyModel.__table__.c.id.default is not None
    assert BigIntPrimaryKeyModel.__table__.c.id.default.name == "test_bigint_id_seq"


def test_identity_ddl_for_oracle() -> None:
    """Test Identity DDL generation for Oracle."""
    from advanced_alchemy.base import IdentityAuditBase

    class OracleIdentityAuditBaseModel(IdentityAuditBase):
        __tablename__ = "test_oracle"

    create_stmt = CreateTable(cast(Table, OracleIdentityAuditBaseModel.__table__))
    oracle_ddl = str(create_stmt.compile(dialect=oracle.dialect()))  # type: ignore[no-untyped-call,unused-ignore]

    # Oracle should generate IDENTITY
    assert "GENERATED BY DEFAULT AS IDENTITY" in oracle_ddl


def test_identity_ddl_for_mssql() -> None:
    """Test Identity DDL generation for SQL Server."""
    from advanced_alchemy.base import IdentityAuditBase

    class MSSQLIdentityAuditBaseModel(IdentityAuditBase):
        __tablename__ = "test_mssql"

    create_stmt = CreateTable(cast(Table, MSSQLIdentityAuditBaseModel.__table__))
    mssql_ddl = str(create_stmt.compile(dialect=mssql.dialect()))  # type: ignore[no-untyped-call,unused-ignore]

    # SQL Server should generate IDENTITY
    assert "IDENTITY(1,1)" in mssql_ddl


def test_identity_works_with_sqlite() -> None:
    """Test that Identity columns work with SQLite (fallback to autoincrement)."""
    from advanced_alchemy.base import IdentityAuditBase

    class SQLiteIdentityAuditBaseModel(IdentityAuditBase):
        __tablename__ = "test_sqlite"

    # Create an in-memory SQLite engine
    engine = create_engine("sqlite:///:memory:")
    cast(Table, SQLiteIdentityAuditBaseModel.__table__).create(engine)

    # Should not raise any errors
    assert True  # If we get here, it worked


def test_registry_type_annotation_map_has_no_protocol_keys() -> None:
    """Regression test for https://github.com/litestar-org/advanced-alchemy/issues/477.

    ``type_annotation_map`` is resolved by SQLAlchemy through an exact/``__mro__``
    dictionary lookup that rejects supertype matches. A ``Protocol`` (such as the
    now-removed ``DataclassProtocol`` entry) is never present in the ``__mro__`` of
    a class that structurally satisfies it, so a Protocol key can never match and
    is misleading dead configuration. Guard against reintroducing one.
    """
    protocol_keys = [key for key in orm_registry.type_annotation_map if getattr(key, "_is_protocol", False)]
    assert protocol_keys == []


def test_dataclass_column_resolves_via_custom_annotation_map() -> None:
    """A concrete dataclass resolves only when registered explicitly.

    This is the supported replacement for the removed ``DataclassProtocol`` entry:
    users map their own concrete dataclass type, which lands in the registry as an
    exact key and therefore resolves.
    """

    @dataclass
    class ExtraData:
        before: int

    registry = create_registry(custom_annotation_map={ExtraData: JsonB})

    resolved = registry._resolve_type(ExtraData)  # pyright: ignore[reportPrivateUsage]
    assert resolved is not None


def test_registry_type_annotation_map_has_no_msgspec_struct_key() -> None:
    """Regression test for https://github.com/litestar-org/advanced-alchemy/issues/772.

    ``type_annotation_map`` is resolved by SQLAlchemy through an exact/``__mro__``
    dictionary lookup that rejects supertype matches (``_resolve_for_python_type``
    returns ``None`` unless ``python_type is matched_on_flattened``). A base ``Struct``
    key is therefore found in a concrete struct's ``__mro__`` but rejected, so it only
    ever matched the literal ``Mapped[Struct]`` annotation and never a user-defined
    subclass -- the realistic case. Like the removed ``DataclassProtocol`` entry, it
    was misleading dead configuration. Guard against reintroducing it.
    """
    if not MSGSPEC_INSTALLED:
        pytest.skip("msgspec not installed")

    from msgspec import Struct

    assert Struct not in orm_registry.type_annotation_map


def test_struct_column_resolves_via_custom_annotation_map() -> None:
    """A concrete msgspec struct resolves only when registered explicitly.

    This is the supported replacement for the removed ``Struct`` entry: users map
    their own concrete struct type, which lands in the registry as an exact key and
    therefore resolves.
    """
    if not MSGSPEC_INSTALLED:
        pytest.skip("msgspec not installed")

    from msgspec import Struct

    class MyStruct(Struct):
        a: int

    registry = create_registry(custom_annotation_map={MyStruct: JsonB})

    resolved = registry._resolve_type(MyStruct)  # pyright: ignore[reportPrivateUsage]
    assert resolved is not None


class PlainDeclarativeBase(DeclarativeBase):
    """A declarative base with no Advanced Alchemy mixins."""


class PlainModel(PlainDeclarativeBase):
    """A model built directly on ``sqlalchemy.orm.DeclarativeBase``."""

    __tablename__ = "test_model_protocol_plain"

    id: Mapped[int] = mapped_column(primary_key=True)


class AAModel(UUIDBase):
    """A model built on Advanced Alchemy's own base."""

    __tablename__ = "test_model_protocol_aa"


class PlainModelRepository(SQLAlchemySyncRepository[PlainModel]):
    """The ``ModelT`` bound must accept plain declarative models."""

    model_type = PlainModel


class AAModelRepository(SQLAlchemySyncRepository[AAModel]):
    """The ``ModelT`` bound must accept Advanced Alchemy models."""

    model_type = AAModel


def test_plain_declarative_model_satisfies_protocol_statically() -> None:
    instance: ModelProtocol = PlainModel(id=1)
    assert isinstance(instance, ModelProtocol)


def test_advanced_alchemy_model_satisfies_protocol_statically() -> None:
    instance: ModelProtocol = AAModel()
    assert isinstance(instance, ModelProtocol)


def test_sentinel_mixin_compatible_with_mapped_as_dataclass_and_subsequent_models() -> None:
    """SentinelMixin works with MappedAsDataclass without warnings or mutating subsequent non-dataclass models."""
    with warnings.catch_warnings(record=True) as recorded_warnings:
        warnings.simplefilter("always")

        class DataclassBase(MappedAsDataclass, DeclarativeBase):
            pass

        class DataclassSentinelModel(DataclassBase, SentinelMixin):
            __tablename__ = "test_dc_sentinel_model"
            id: Mapped[int] = mapped_column(primary_key=True, init=False)
            name: Mapped[str] = mapped_column()

        class StandardSentinelModel(PlainDeclarativeBase, SentinelMixin):
            __tablename__ = "test_std_sentinel_model"
            id: Mapped[int] = mapped_column(primary_key=True)
            name: Mapped[str] = mapped_column()

    dcmx_warnings = [w for w in recorded_warnings if "not a dataclass" in str(w.message)]
    assert dcmx_warnings == []

    dc_instance = DataclassSentinelModel(name="alpha")
    assert dc_instance.name == "alpha"
    assert [f.name for f in fields(DataclassSentinelModel)] == ["id", "name"]
    assert "sa_orm_sentinel" in DataclassSentinelModel.__table__.c

    std_instance = StandardSentinelModel(id=1, name="beta")
    assert std_instance.name == "beta"
    assert "sa_orm_sentinel" in StandardSentinelModel.__table__.c
    assert list(StandardSentinelModel.__table__.c.keys()) == ["id", "name", "sa_orm_sentinel"]


def test_mixin_modules_import_without_sqlalchemy_deprecation_warnings() -> None:
    """Importing all mixin modules and Litestar session stores emits no SQLAlchemy deprecation warnings."""
    repo_root = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": repo_root}
    script = (
        "import importlib\n"
        "for name in ("
        "'advanced_alchemy.mixins',"
        "'advanced_alchemy.mixins.audit',"
        "'advanced_alchemy.mixins.bigint',"
        "'advanced_alchemy.mixins.nanoid',"
        "'advanced_alchemy.mixins.sentinel',"
        "'advanced_alchemy.mixins.slug',"
        "'advanced_alchemy.mixins.unique',"
        "'advanced_alchemy.mixins.uuid',"
        "'advanced_alchemy.extensions.litestar.session',"
        "'advanced_alchemy.extensions.litestar.store'"
        "):\n"
        "    importlib.import_module(name)\n"
    )
    result = subprocess.run(
        [sys.executable, "-W", "error::sqlalchemy.exc.SADeprecationWarning", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_audit_columns_not_indexed_by_default() -> None:
    """Verify AuditColumns does not add indexes to created_at or updated_at."""
    from sqlalchemy import String, Table
    from sqlalchemy.orm import DeclarativeBase, mapped_column

    from advanced_alchemy.base import CommonTableAttributes
    from advanced_alchemy.mixins import AuditColumns

    class Base(CommonTableAttributes, DeclarativeBase):
        pass

    class UnindexedModel(Base, AuditColumns):
        __tablename__ = "unindexed_audit_model"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    table = UnindexedModel.__table__
    assert isinstance(table, Table)
    assert table.c.created_at.index is not True
    assert table.c.updated_at.index is not True
    indexed_columns = {col.name for idx in table.indexes for col in idx.columns}
    assert "created_at" not in indexed_columns
    assert "updated_at" not in indexed_columns


@pytest.mark.parametrize("dialect_url", ["sqlite://", "postgresql://"])
def test_audit_columns_indexed_creates_table_indexes_and_ddl(dialect_url: str) -> None:
    """Verify AuditColumnsIndexed creates indexes on created_at and updated_at across dialects."""
    from sqlalchemy import String, Table, create_mock_engine
    from sqlalchemy.orm import DeclarativeBase, mapped_column
    from sqlalchemy.schema import CreateIndex

    from advanced_alchemy.base import CommonTableAttributes
    from advanced_alchemy.mixins import AuditColumnsIndexed

    class Base(CommonTableAttributes, DeclarativeBase):
        pass

    class IndexedModel(Base, AuditColumnsIndexed):
        __tablename__ = "indexed_audit_model"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    table = IndexedModel.__table__
    assert isinstance(table, Table)
    assert table.c.created_at.index is True
    assert table.c.updated_at.index is True
    indexed_columns = {col.name for idx in table.indexes for col in idx.columns}
    assert indexed_columns == {"created_at", "updated_at"}

    dialect = create_mock_engine(dialect_url, lambda *_: None).dialect
    compiled = [str(CreateIndex(idx).compile(dialect=dialect)) for idx in table.indexes]
    assert any("created_at" in sql for sql in compiled)
    assert any("updated_at" in sql for sql in compiled)


def test_audit_columns_indexed_database_creation_and_tz_validation() -> None:
    """Verify database index creation and inherited timezone validation."""
    import datetime as dt

    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import DeclarativeBase, mapped_column

    from advanced_alchemy.base import CommonTableAttributes
    from advanced_alchemy.mixins import AuditColumns, AuditColumnsIndexed

    class Base(CommonTableAttributes, DeclarativeBase):
        pass

    class EventModel(Base, AuditColumnsIndexed):
        __tablename__ = "event_audit_model"
        id: Mapped[int] = mapped_column(primary_key=True)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    try:
        inspector = inspect(engine)
        db_indexed_cols = {col for idx in inspector.get_indexes("event_audit_model") for col in idx["column_names"]}
        assert db_indexed_cols == {"created_at", "updated_at"}

        naive_dt = dt.datetime(2025, 1, 1, 12, 0, 0)
        instance = EventModel(id=1, created_at=naive_dt, updated_at=naive_dt)
        assert isinstance(instance, AuditColumns)
        assert instance.created_at.tzinfo == dt.timezone.utc
        assert instance.updated_at.tzinfo == dt.timezone.utc
    finally:
        engine.dispose()


def test_audit_columns_indexed_re_exports() -> None:
    """Verify AuditColumnsIndexed is exported from mixins and Litestar extension."""
    from advanced_alchemy.extensions.litestar.mixins import AuditColumnsIndexed as LitestarAuditColumnsIndexed
    from advanced_alchemy.mixins import AuditColumnsIndexed

    assert LitestarAuditColumnsIndexed is AuditColumnsIndexed


def test_model_to_dict_invalidates_mapper_cache_on_add_property() -> None:
    """Verify model_to_dict and to_dict include columns added via add_property and skip unloaded columns."""

    class _LocalBase(DeclarativeBase):
        pass

    class _Item(BasicAttributes, _LocalBase):
        __tablename__ = "base_cache_invalidation_item"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    initial = _Item(id=1, name="alpha")
    assert model_to_dict(initial) == {"id": 1, "name": "alpha"}
    assert initial.to_dict() == {"id": 1, "name": "alpha"}

    extra_col: Column[str] = Column("extra", String(20))
    _Item.__table__.append_column(extra_col)
    _Item.__mapper__.add_property("extra", extra_col)

    updated = _Item(id=2, name="beta", extra="tag")  # type: ignore[call-arg]
    assert model_to_dict(updated) == {"id": 2, "name": "beta", "extra": "tag"}
    assert updated.to_dict() == {"id": 2, "name": "beta", "extra": "tag"}

    engine = create_engine("sqlite:///:memory:")
    _LocalBase.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            session.add(updated)
            session.commit()
        with Session(engine) as session:
            loaded = session.scalars(select(_Item).options(load_only(_Item.id, _Item.name)).limit(1)).one()
            dumped = model_to_dict(loaded)
            assert set(dumped) == {"id", "name"}
    finally:
        engine.dispose()


def test_registry_loads_pydantic_type_annotations_lazily() -> None:
    """Verify orm_registry avoids importing pydantic upfront but resolves pydantic types once imported."""
    import importlib.util
    import subprocess
    import sys

    if importlib.util.find_spec("pydantic") is None:
        pytest.skip("pydantic not installed")

    script = """
import sys
from sqlalchemy.orm import Mapped

import advanced_alchemy.base as aa_base

assert "pydantic" not in sys.modules

from pydantic import EmailStr, Json
from sqlalchemy import String
from advanced_alchemy.types import JsonB

class LazyPydanticModel(aa_base.UUIDBase):
    __tablename__ = "test_lazy_pydantic_registry"
    email: Mapped[EmailStr]
    payload: Mapped[Json]

assert isinstance(LazyPydanticModel.__table__.c.email.type, String)
assert LazyPydanticModel.__table__.c.payload.type is JsonB
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_lazy_type_annotation_registry_resolves_pydantic_without_private_override() -> None:
    """_LazyTypeAnnotationRegistry resolves Pydantic types via type_annotation_map without overriding _resolve_type."""
    pydantic = pytest.importorskip("pydantic")
    email_str_type = pydantic.EmailStr

    reg = create_registry()
    assert "_resolve_type" not in type(reg).__dict__

    class _Base(DeclarativeBase):
        registry = reg

    email_annotation: Any = cast("Any", Mapped)[email_str_type]
    contact_cls = type(
        "_Contact",
        (_Base,),
        {
            "__tablename__": "lazy_reg_contact",
            "__annotations__": {"id": Mapped[int], "email": email_annotation},
            "id": mapped_column(primary_key=True),
        },
    )

    assert isinstance(contact_cls.__table__.c["email"].type, String)


def test_touch_updated_timestamp_edge_cases_on_real_sqlite() -> None:
    """Verify touch_updated_timestamp across MutableDict, flag_modified, deferred, merge, and relationship-only edits."""
    from sqlalchemy import JSON, ForeignKey, Integer, event
    from sqlalchemy.ext.mutable import MutableDict, MutableList
    from sqlalchemy.orm import deferred, relationship
    from sqlalchemy.orm.attributes import flag_modified

    from advanced_alchemy._listeners import touch_updated_timestamp
    from advanced_alchemy.types import DateTimeUTC

    class _Base(DeclarativeBase):
        pass

    class _Parent(_Base):
        __tablename__ = "touch_parent"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(50))
        bio: Mapped[str] = deferred(mapped_column(String(100), default="initial"))
        meta: Mapped[dict[str, Any]] = mapped_column(MutableDict.as_mutable(JSON), default=dict)
        tags: Mapped[list[str]] = mapped_column(MutableList.as_mutable(JSON), default=list)
        raw_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
        updated_at: Mapped[dt.datetime] = mapped_column(
            DateTimeUTC(timezone=True),
            default=lambda: dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc),
        )
        children: Mapped[list[_Child]] = relationship(back_populates="parent")

    class _Child(_Base):
        __tablename__ = "touch_child"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("touch_parent.id"))
        parent: Mapped[_Parent] = relationship(back_populates="children")

    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)
    event.listen(Session, "before_flush", touch_updated_timestamp)
    initial_ts = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
    try:
        with Session(engine) as session:
            p = _Parent(id=1, name="a", bio="b", meta={"k": 1}, tags=["x"], raw_json={"r": 1}, updated_at=initial_ts)
            session.add(p)
            session.commit()
            assert p.updated_at == initial_ts

            # 1. Relationship-only edit does not touch parent.updated_at
            p.children.append(_Child(id=10))
            session.commit()
            assert p.updated_at == initial_ts

            # 2. No-op assign does not touch updated_at
            p.name = "a"
            session.commit()
            assert p.updated_at == initial_ts

            # 3. MutableDict in-place mutation touches updated_at
            p.meta["k"] = 2
            session.commit()
            ts_after_dict = p.updated_at
            assert ts_after_dict > initial_ts

            # 4. MutableList in-place mutation touches updated_at
            p.updated_at = initial_ts
            session.commit()
            assert p.updated_at == initial_ts  # explicit updated_at preserved!

            p.tags.append("y")
            session.commit()
            assert p.updated_at > initial_ts

            # 5. flag_modified touches updated_at
            p.updated_at = initial_ts
            session.commit()
            p.raw_json["r"] = 2
            flag_modified(p, "raw_json")
            session.commit()
            assert p.updated_at > initial_ts

            # 6. Deferred column assignment touches updated_at
            p.updated_at = initial_ts
            session.commit()
            session.expire(p)
            p.bio = "new-bio"
            session.commit()
            assert p.updated_at > initial_ts

            # 7. session.merge touches updated_at
            p.updated_at = initial_ts
            session.commit()
            merged = session.merge(_Parent(id=1, name="merged-name"))
            session.commit()
            assert merged.updated_at > initial_ts
    finally:
        event.remove(Session, "before_flush", touch_updated_timestamp)
        engine.dispose()

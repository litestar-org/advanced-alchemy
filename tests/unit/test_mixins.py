import datetime as dt

from sqlalchemy import String, Table, create_engine, create_mock_engine, inspect
from sqlalchemy.dialects.sqlite.base import SQLiteDialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.schema import CreateIndex

from advanced_alchemy.base import CommonTableAttributes
from advanced_alchemy.mixins import AuditColumns, AuditColumnsIndexed


def test_audit_columns_not_indexed_by_default() -> None:
    """Verify AuditColumns does not add indexes to created_at or updated_at."""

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


def test_audit_columns_indexed_creates_table_indexes_and_ddl() -> None:
    """Verify AuditColumnsIndexed creates indexes on created_at and updated_at."""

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

    pg_dialect = create_mock_engine("postgresql://", lambda *_: None).dialect
    for dialect in (SQLiteDialect(), pg_dialect):
        compiled = [str(CreateIndex(idx).compile(dialect=dialect)) for idx in table.indexes]
        assert any("created_at" in sql for sql in compiled)
        assert any("updated_at" in sql for sql in compiled)


def test_audit_columns_indexed_database_creation_and_tz_validation() -> None:
    """Verify database index creation and inherited timezone validation."""

    class Base(CommonTableAttributes, DeclarativeBase):
        pass

    class EventModel(Base, AuditColumnsIndexed):
        __tablename__ = "event_audit_model"
        id: Mapped[int] = mapped_column(primary_key=True)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    inspector = inspect(engine)
    db_indexed_cols = {col for idx in inspector.get_indexes("event_audit_model") for col in idx["column_names"]}
    assert db_indexed_cols == {"created_at", "updated_at"}

    naive_dt = dt.datetime(2025, 1, 1, 12, 0, 0)
    instance = EventModel(id=1, created_at=naive_dt, updated_at=naive_dt)
    assert isinstance(instance, AuditColumns)
    assert instance.created_at.tzinfo == dt.timezone.utc
    assert instance.updated_at.tzinfo == dt.timezone.utc
    engine.dispose()


def test_audit_columns_indexed_re_exports() -> None:
    """Verify AuditColumnsIndexed is exported from mixins and Litestar extension."""
    from advanced_alchemy.extensions.litestar.mixins import AuditColumnsIndexed as LitestarAuditColumnsIndexed

    assert LitestarAuditColumnsIndexed is AuditColumnsIndexed

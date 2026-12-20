"""Unit tests for the dialect-aware ``Vector`` type."""

import array
import importlib
import subprocess
import sys
import textwrap
from typing import Any, Optional, cast

import pytest
from sqlalchemy import Column, Integer, Table, create_engine, insert, select
from sqlalchemy.dialects import oracle as oracle_dialect_mod
from sqlalchemy.dialects import postgresql as postgresql_dialect_mod
from sqlalchemy.dialects import sqlite as sqlite_dialect_mod
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON

from advanced_alchemy.types import Vector


def test_vector_is_publicly_exported() -> None:
    """``Vector`` is part of the public ``advanced_alchemy.types`` API."""
    import advanced_alchemy.types as aa_types

    assert "Vector" in aa_types.__all__
    assert aa_types.Vector is Vector


def test_vector_import_does_not_load_optional_backends() -> None:
    """Importing ``advanced_alchemy.types`` must not import ``pgvector`` or ``oracledb``."""
    script = textwrap.dedent(
        """
        import sys
        import advanced_alchemy.types  # noqa: F401

        assert "pgvector" not in sys.modules, "pgvector loaded eagerly: " + repr(sorted(sys.modules))
        assert "oracledb" not in sys.modules, "oracledb loaded eagerly: " + repr(sorted(sys.modules))
        """,
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_vector_constructor_records_dim_and_storage_format() -> None:
    vec = Vector(1536)
    assert vec.dim == 1536
    assert vec.storage_format == "FLOAT32"
    assert repr(vec) == "Vector(dim=1536, storage_format='FLOAT32')"

    vec64 = Vector(8, storage_format="FLOAT64")
    assert vec64.dim == 8
    assert vec64.storage_format == "FLOAT64"
    assert repr(vec64) == "Vector(dim=8, storage_format='FLOAT64')"


def test_vector_default_impl_is_json() -> None:
    """The cross-dialect fallback ``impl`` is JSON so unknown dialects round-trip lists."""
    assert Vector.impl is JSON
    assert Vector.cache_ok is True


def test_vector_sqlite_falls_back_to_json() -> None:
    """On dialects without a native vector type, ``Vector`` resolves to JSON."""
    dialect = sqlite_dialect_mod.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    resolved = Vector(3).dialect_impl(dialect)
    assert isinstance(resolved.impl, JSON)


def test_vector_postgresql_uses_pgvector_when_available() -> None:
    """On PostgreSQL/CockroachDB, ``Vector`` selects the ``pgvector`` impl."""
    pytest.importorskip("pgvector.sqlalchemy")
    from pgvector.sqlalchemy import Vector as PgVector  # pyright: ignore[reportMissingTypeStubs]

    dialect = postgresql_dialect_mod.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    resolved = Vector(1536).dialect_impl(dialect)
    assert isinstance(resolved.impl, PgVector)
    assert resolved.impl.dim == 1536


def test_vector_postgresql_without_pgvector_falls_back_to_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """If ``pgvector`` cannot be imported, PostgreSQL emits the JSON fallback."""
    real_import = importlib.import_module

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("pgvector"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    monkeypatch.setitem(sys.modules, "pgvector", None)
    monkeypatch.setitem(sys.modules, "pgvector.sqlalchemy", None)

    dialect = postgresql_dialect_mod.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    resolved = Vector(4).dialect_impl(dialect)
    assert isinstance(resolved.impl, JSON)


def test_vector_oracle_uses_native_vector_type() -> None:
    """On Oracle, ``Vector`` selects ``oracle.VECTOR`` with the requested storage format."""
    from sqlalchemy.dialects.oracle import VECTOR, VectorStorageFormat

    dialect = oracle_dialect_mod.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    resolved = Vector(1024, storage_format="FLOAT64").dialect_impl(dialect)
    assert isinstance(resolved.impl, VECTOR)
    assert resolved.impl.dim == 1024
    assert resolved.impl.storage_format is VectorStorageFormat.FLOAT64


def test_vector_oracle_ddl_compiles_with_dim_and_format() -> None:
    """DDL for ``Vector`` on Oracle includes the dimension and storage format."""

    class _Base(DeclarativeBase):
        pass

    class _OracleVectorModel(_Base):
        __tablename__ = "oracle_vector_model"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        embedding: Mapped[list[float]] = mapped_column(Vector(8, storage_format="FLOAT32"))

    dialect = oracle_dialect_mod.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    ddl = str(_OracleVectorModel.__table__.c.embedding.type.compile(dialect=dialect))  # type: ignore[no-untyped-call,unused-ignore]
    assert "VECTOR" in ddl
    assert "8" in ddl
    assert "FLOAT32" in ddl


def test_vector_process_result_value_normalizes_array_array() -> None:
    """Oracle's ``array.array`` result is normalized to ``list[float]``."""
    vec = Vector(3)
    raw = array.array("f", [1.0, 2.0, 3.0])
    assert vec.process_result_value(raw, oracle_dialect_mod.dialect()) == [1.0, 2.0, 3.0]  # type: ignore[no-untyped-call,unused-ignore]


def test_vector_process_result_value_normalizes_tolist_result() -> None:
    """Anything that exposes ``.tolist()`` (numpy arrays, pgvector results) is normalized."""

    class FakeNumpy:
        def __init__(self, values: list[float]) -> None:
            self._values = values

        def tolist(self) -> list[float]:
            return list(self._values)

    vec = Vector(2)
    assert vec.process_result_value(FakeNumpy([0.5, 0.25]), postgresql_dialect_mod.dialect()) == [0.5, 0.25]  # type: ignore[no-untyped-call,unused-ignore]


def test_vector_process_result_value_preserves_none() -> None:
    """``None`` survives the result normalization step unchanged."""
    assert Vector(4).process_result_value(None, sqlite_dialect_mod.dialect()) is None  # type: ignore[no-untyped-call,unused-ignore]


def test_vector_process_result_value_returns_list_for_plain_iterable() -> None:
    """JSON fallback returns the plain ``list`` directly without copying or wraps non-list sequences."""
    vec = Vector(3)
    raw_list = [1.0, 2.0, 3.0]
    assert vec.process_result_value(raw_list, sqlite_dialect_mod.dialect()) is raw_list  # type: ignore[no-untyped-call,unused-ignore]

    class FakeNonListToList:
        def tolist(self) -> tuple[float, ...]:
            return (1.0, 2.0, 3.0)

    converted = vec.process_result_value(FakeNonListToList(), sqlite_dialect_mod.dialect())  # type: ignore[no-untyped-call,unused-ignore]
    assert type(converted) is list
    assert converted == [1.0, 2.0, 3.0]


def test_vector_distance_methods_exist_on_column() -> None:
    """``Vector`` columns expose pgvector-compatible distance comparator methods."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    assert hasattr(column, "cosine_distance")
    assert hasattr(column, "l2_distance")
    assert hasattr(column, "l1_distance")
    assert hasattr(column, "max_inner_product")


def test_vector_cosine_distance_postgresql_emits_operator() -> None:
    """Cosine distance compiles to the pgvector ``<=>`` operator on PostgreSQL."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.cosine_distance([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=postgresql_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "<=>" in sql


def test_vector_l2_distance_postgresql_emits_operator() -> None:
    """L2 distance compiles to the pgvector ``<->`` operator on PostgreSQL."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.l2_distance([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=postgresql_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "<->" in sql


def test_vector_l1_distance_postgresql_emits_operator() -> None:
    """L1 distance compiles to the pgvector ``<+>`` operator on PostgreSQL."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.l1_distance([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=postgresql_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "<+>" in sql


def test_vector_max_inner_product_postgresql_emits_operator() -> None:
    """Negative inner product compiles to the pgvector ``<#>`` operator on PostgreSQL."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.max_inner_product([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=postgresql_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "<#>" in sql


def test_vector_cosine_distance_oracle_emits_vector_distance() -> None:
    """Cosine distance compiles to ``VECTOR_DISTANCE(..., COSINE)`` on Oracle 23ai."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.cosine_distance([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=oracle_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "VECTOR_DISTANCE" in sql
    assert "COSINE" in sql


def test_vector_l2_distance_oracle_uses_euclidean_metric() -> None:
    """L2 distance maps to the Oracle ``EUCLIDEAN`` metric."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.l2_distance([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=oracle_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "VECTOR_DISTANCE" in sql
    assert "EUCLIDEAN" in sql


def test_vector_l1_distance_oracle_uses_manhattan_metric() -> None:
    """L1 distance maps to the Oracle ``MANHATTAN`` metric."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.l1_distance([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=oracle_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "VECTOR_DISTANCE" in sql
    assert "MANHATTAN" in sql


def test_vector_max_inner_product_oracle_uses_dot_metric() -> None:
    """Negative inner product maps to the Oracle ``DOT`` metric."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.max_inner_product([1.0, 2.0, 3.0])
    sql = str(statement.compile(dialect=oracle_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "VECTOR_DISTANCE" in sql
    assert "DOT" in sql


def test_vector_distance_is_cacheable() -> None:
    """Distance expressions generate a SQLAlchemy cache key keyed on operands and metric."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    cosine = column.cosine_distance([1.0, 2.0, 3.0])
    l2 = column.l2_distance([1.0, 2.0, 3.0])
    assert cosine._generate_cache_key() is not None  # pyright: ignore[reportPrivateUsage]
    assert cosine._generate_cache_key() == column.cosine_distance([1.0, 2.0, 3.0])._generate_cache_key()  # pyright: ignore[reportPrivateUsage]
    assert cosine._generate_cache_key() != l2._generate_cache_key()  # pyright: ignore[reportPrivateUsage]


def test_vector_distance_unsupported_dialect_raises() -> None:
    """Distance operations require a native vector backend; JSON fallback raises clearly."""
    column: Column[list[float]] = Column("embedding", Vector(3))
    statement = column.cosine_distance([1.0, 2.0, 3.0])
    with pytest.raises(NotImplementedError):
        str(statement.compile(dialect=sqlite_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]


def test_vector_distance_usable_in_order_by_on_postgresql() -> None:
    """Distance expressions work as ``ORDER BY`` keys for nearest-neighbour search."""

    class _Base(DeclarativeBase):
        pass

    class _PgVectorModel(_Base):
        __tablename__ = "pg_vector_order_by_model"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        embedding: Mapped[list[float]] = mapped_column(Vector(3))

    statement = select(_PgVectorModel).order_by(_PgVectorModel.embedding.cosine_distance([1.0, 2.0, 3.0]))
    sql = str(statement.compile(dialect=postgresql_dialect_mod.dialect()))  # type: ignore[no-untyped-call,unused-ignore]
    assert "ORDER BY" in sql
    assert "<=>" in sql


def test_vector_sqlite_round_trip_via_json_fallback() -> None:
    """End-to-end: insert a vector on SQLite and round-trip it back as ``list[float]``."""

    class _Base(DeclarativeBase):
        pass

    class _SqliteVectorModel(_Base):
        __tablename__ = "vector_round_trip_model"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        embedding: Mapped[list[float]] = mapped_column(Vector(3))

    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)
    table = cast(Table, _SqliteVectorModel.__table__)
    with engine.begin() as conn:
        conn.execute(insert(table).values(id=1, embedding=[0.1, 0.2, 0.3]))
        row: Optional[Any] = conn.execute(select(table.c.embedding).where(table.c.id == 1)).first()
    assert row is not None
    assert row[0] == [0.1, 0.2, 0.3]


def test_vector_subclass_repr_uses_subclass_name() -> None:
    class CustomVector(Vector):
        pass

    assert repr(CustomVector(4)) == "CustomVector(dim=4, storage_format='FLOAT32')"


def _duckdb_dialect() -> Any:
    """Create a DuckDB SQLAlchemy dialect instance for unit testing."""
    duckdb_engine = pytest.importorskip("duckdb_engine")
    return duckdb_engine.Dialect()


def test_vector_duckdb_ddl_compiles_fixed_and_unbounded() -> None:
    """On DuckDB, ``Vector(dim)`` compiles to ``FLOAT[dim]`` and ``Vector()`` to ``FLOAT[]``."""
    dialect = _duckdb_dialect()
    assert Vector(3).compile(dialect=dialect) == "FLOAT[3]"
    assert Vector(1536).compile(dialect=dialect) == "FLOAT[1536]"
    assert Vector().compile(dialect=dialect) == "FLOAT[]"


def test_vector_duckdb_distance_compilers() -> None:
    """DuckDB distance comparators emit native array distance functions with typed casts."""
    dialect = _duckdb_dialect()
    column: Column[list[float]] = Column("embedding", Vector(3))

    cosine_sql = str(column.cosine_distance([1.0, 2.0, 3.0]).compile(dialect=dialect))
    assert "array_cosine_distance(" in cosine_sql
    assert "CAST(" in cosine_sql
    assert "FLOAT[3]" in cosine_sql

    l2_sql = str(column.l2_distance([1.0, 2.0, 3.0]).compile(dialect=dialect))
    assert "array_distance(" in l2_sql
    assert "FLOAT[3]" in l2_sql

    inner_sql = str(column.max_inner_product([1.0, 2.0, 3.0]).compile(dialect=dialect))
    assert "array_negative_inner_product(" in inner_sql
    assert "FLOAT[3]" in inner_sql


def test_vector_duckdb_l1_distance_raises() -> None:
    """DuckDB has no native L1 distance function and raises ``NotImplementedError``."""
    dialect = _duckdb_dialect()
    column: Column[list[float]] = Column("embedding", Vector(3))
    with pytest.raises(NotImplementedError, match="DuckDB"):
        str(column.l1_distance([1.0, 2.0, 3.0]).compile(dialect=dialect))


@pytest.mark.parametrize("bad_dim", [0, -1, True, False])
def test_vector_rejects_non_positive_or_bool_dim(bad_dim: Any) -> None:
    """Vector validates that dim is None or a positive integer."""
    with pytest.raises(ValueError, match="positive integer"):
        Vector(bad_dim)


def test_vector_duckdb_unbounded_distance_compiles_list_functions() -> None:
    """Unbounded Vector() uses DuckDB list_* distance functions for FLOAT[] columns."""
    dialect = _duckdb_dialect()
    column: Column[list[float]] = Column("embedding", Vector())
    assert "list_cosine_distance(" in str(column.cosine_distance([1.0, 0.0]).compile(dialect=dialect))
    assert "list_distance(" in str(column.l2_distance([1.0, 0.0]).compile(dialect=dialect))
    assert "list_negative_inner_product(" in str(column.max_inner_product([1.0, 0.0]).compile(dialect=dialect))


def test_vector_duckdb_round_trip_and_distance_ordering() -> None:
    """End-to-end: DuckDB ``FLOAT[3]`` and unbounded ``FLOAT[]`` round-trip and native distance ordering."""
    pytest.importorskip("duckdb")
    pytest.importorskip("duckdb_engine")

    class _Base(DeclarativeBase):
        pass

    class _DuckDBVectorModel(_Base):
        __tablename__ = "duckdb_vector_unit_model"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        embedding: Mapped[list[float]] = mapped_column(Vector(3))
        unbounded: Mapped[Optional[list[float]]] = mapped_column(Vector(), nullable=True)

    engine = create_engine("duckdb:///:memory:")
    _Base.metadata.create_all(engine)
    table = cast(Table, _DuckDBVectorModel.__table__)
    query_vec = [1.0, 0.0, 0.0]

    try:
        with engine.begin() as conn:
            conn.execute(
                insert(table),
                [
                    {"id": 1, "embedding": [0.0, 1.0, 0.0], "unbounded": [0.0, 1.0, 0.0]},
                    {"id": 2, "embedding": [1.0, 0.0, 0.0], "unbounded": [1.0, 0.0, 0.0]},
                    {"id": 3, "embedding": [0.9, 0.1, 0.0], "unbounded": [0.9, 0.1, 0.0]},
                    {"id": 4, "embedding": [0.0, 0.0, 1.0], "unbounded": None},
                ],
            )
            row: Optional[Any] = conn.execute(
                select(table.c.embedding, table.c.unbounded).where(table.c.id == 2)
            ).first()
            assert row is not None
            assert isinstance(row[0], list)
            assert row[0] == [1.0, 0.0, 0.0]
            assert row[1] == [1.0, 0.0, 0.0]

            null_row: Optional[Any] = conn.execute(select(table.c.unbounded).where(table.c.id == 4)).first()
            assert null_row is not None
            assert null_row[0] is None

            cosine_ids = (
                conn.execute(
                    select(table.c.id)
                    .where(table.c.id < 4)
                    .order_by(_DuckDBVectorModel.embedding.cosine_distance(query_vec))
                )
                .scalars()
                .all()
            )
            assert cosine_ids == [2, 3, 1]

            l2_ids = (
                conn.execute(
                    select(table.c.id)
                    .where(table.c.id < 4)
                    .order_by(_DuckDBVectorModel.embedding.l2_distance(query_vec))
                )
                .scalars()
                .all()
            )
            assert l2_ids == [2, 3, 1]

            inner_ids = (
                conn.execute(
                    select(table.c.id)
                    .where(table.c.id < 4)
                    .order_by(_DuckDBVectorModel.embedding.max_inner_product(query_vec))
                )
                .scalars()
                .all()
            )
            assert inner_ids == [2, 3, 1]

            unbounded_cosine_ids = (
                conn.execute(
                    select(table.c.id)
                    .where(table.c.unbounded.is_not(None))
                    .order_by(_DuckDBVectorModel.unbounded.cosine_distance(query_vec))
                )
                .scalars()
                .all()
            )
            assert unbounded_cosine_ids == [2, 3, 1]

            unbounded_l2_ids = (
                conn.execute(
                    select(table.c.id)
                    .where(table.c.unbounded.is_not(None))
                    .order_by(_DuckDBVectorModel.unbounded.l2_distance(query_vec))
                )
                .scalars()
                .all()
            )
            assert unbounded_l2_ids == [2, 3, 1]

            unbounded_inner_ids = (
                conn.execute(
                    select(table.c.id)
                    .where(table.c.unbounded.is_not(None))
                    .order_by(_DuckDBVectorModel.unbounded.max_inner_product(query_vec))
                )
                .scalars()
                .all()
            )
            assert unbounded_inner_ids == [2, 3, 1]
    finally:
        engine.dispose()


def test_vector_duckdb_reads_existing_json_column_as_floats() -> None:
    """Verify legacy DuckDB JSON vector columns decode back to ``list[float]``, not characters."""
    pytest.importorskip("duckdb")
    pytest.importorskip("duckdb_engine")

    from sqlalchemy import JSON, MetaData

    engine = create_engine("duckdb:///:memory:")
    legacy_meta = MetaData()
    legacy_table = Table(
        "legacy_duckdb_vectors",
        legacy_meta,
        Column("id", Integer, primary_key=True, autoincrement=False),
        Column("embedding", JSON),
    )
    legacy_meta.create_all(engine)

    new_meta = MetaData()
    new_table = Table(
        "legacy_duckdb_vectors",
        new_meta,
        Column("id", Integer, primary_key=True, autoincrement=False),
        Column("embedding", Vector(3)),
    )

    try:
        with engine.begin() as conn:
            conn.execute(insert(legacy_table).values(id=1, embedding=[1.0, 2.0, 3.0]))
            row = conn.execute(select(new_table.c.embedding).where(new_table.c.id == 1)).one()
            assert row[0] == [1.0, 2.0, 3.0]
            assert all(isinstance(v, float) for v in row[0])
    finally:
        engine.dispose()


def test_vector_storage_format_cache_key_isolation() -> None:
    """Vector includes storage_format in cache keys without mutating __dict__."""
    v32 = Vector(3, storage_format="FLOAT32")
    v16 = Vector(3, storage_format="FLOAT16")
    assert v32._static_cache_key != v16._static_cache_key  # pyright: ignore[reportPrivateUsage]
    assert "_static_cache_key" not in v32.__dict__

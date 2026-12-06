"""DuckDB live integration tests for native Vector and dialect capabilities."""

from typing import Any, Optional, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, Integer, Sequence, String, Table, delete, insert, select, update
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from advanced_alchemy.operations import OnConflictUpsert
from advanced_alchemy.types import GUID, BigIntIdentity, JsonB, Vector

pytestmark = [pytest.mark.duckdb, pytest.mark.integration, pytest.mark.xdist_group("duckdb")]


def test_duckdb_vector_round_trip_and_distance_ordering(duckdb_engine: Engine) -> None:
    """DuckDB stores ``Vector(3)`` as ``FLOAT[3]`` and supports native distance ordering."""

    class _Base(DeclarativeBase):
        pass

    class _DuckDBDoc(_Base):
        __tablename__ = "duckdb_cap_vector_doc"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        embedding: Mapped[list[float]] = mapped_column(Vector(3))
        unbounded: Mapped[Optional[list[float]]] = mapped_column(Vector(), nullable=True)

    _Base.metadata.drop_all(duckdb_engine)
    _Base.metadata.create_all(duckdb_engine)
    table = cast(Table, _DuckDBDoc.__table__)
    query_vec = [1.0, 0.0, 0.0]

    try:
        with duckdb_engine.begin() as conn:
            conn.execute(
                insert(table),
                [
                    {"id": 1, "embedding": [0.0, 1.0, 0.0], "unbounded": [1.0, 2.0]},
                    {"id": 2, "embedding": [1.0, 0.0, 0.0], "unbounded": [3.0, 4.0, 5.0]},
                    {"id": 3, "embedding": [0.9, 0.1, 0.0], "unbounded": None},
                ],
            )
            row = conn.execute(select(table.c.embedding, table.c.unbounded).where(table.c.id == 2)).first()
            assert row is not None
            assert row[0] == [1.0, 0.0, 0.0]
            assert row[1] == [3.0, 4.0, 5.0]

            cosine_ids = (
                conn.execute(select(table.c.id).order_by(_DuckDBDoc.embedding.cosine_distance(query_vec)))
                .scalars()
                .all()
            )
            assert cosine_ids == [2, 3, 1]

            l2_ids = (
                conn.execute(select(table.c.id).order_by(_DuckDBDoc.embedding.l2_distance(query_vec))).scalars().all()
            )
            assert l2_ids == [2, 3, 1]

            inner_ids = (
                conn.execute(select(table.c.id).order_by(_DuckDBDoc.embedding.max_inner_product(query_vec)))
                .scalars()
                .all()
            )
            assert inner_ids == [2, 3, 1]
    finally:
        _Base.metadata.drop_all(duckdb_engine)


def test_duckdb_sequence_returning_and_multivalue_insert(duckdb_engine: Engine) -> None:
    """DuckDB supports sequences, multivalue inserts, and ``RETURNING`` on DML."""

    class _Base(DeclarativeBase):
        pass

    seq = Sequence("duckdb_cap_item_seq", metadata=_Base.metadata)

    class _DuckDBItem(_Base):
        __tablename__ = "duckdb_cap_item"
        id: Mapped[int] = mapped_column(BigIntIdentity, seq, server_default=seq.next_value(), primary_key=True)
        name: Mapped[str] = mapped_column(String(100))

    _Base.metadata.drop_all(duckdb_engine)
    _Base.metadata.create_all(duckdb_engine)
    table = cast(Table, _DuckDBItem.__table__)

    try:
        with duckdb_engine.begin() as conn:
            inserted_ids = (
                conn.execute(
                    insert(table).values([{"name": "alpha"}, {"name": "beta"}, {"name": "gamma"}]).returning(table.c.id)
                )
                .scalars()
                .all()
            )
            assert len(inserted_ids) == 3
            assert len(set(inserted_ids)) == 3

            updated = (
                conn.execute(
                    update(table)
                    .where(table.c.id == inserted_ids[0])
                    .values(name="alpha-updated")
                    .returning(table.c.name)
                )
                .scalars()
                .all()
            )
            assert updated == ["alpha-updated"]

            deleted = (
                conn.execute(delete(table).where(table.c.id == inserted_ids[2]).returning(table.c.id)).scalars().all()
            )
            assert deleted == [inserted_ids[2]]
    finally:
        _Base.metadata.drop_all(duckdb_engine)


def test_duckdb_native_uuid_json_and_on_conflict_upsert(duckdb_engine: Engine) -> None:
    """DuckDB supports native ``UUID``, ``JSON``, and ``ON CONFLICT`` upserts."""

    class _Base(DeclarativeBase):
        pass

    class _DuckDBRecord(_Base):
        __tablename__ = "duckdb_cap_record"
        id: Mapped[UUID] = mapped_column(GUID, primary_key=True)
        slug: Mapped[str] = mapped_column(String(100), unique=True)
        payload: Mapped[dict[str, Any]] = mapped_column(JsonB)

    _Base.metadata.drop_all(duckdb_engine)
    _Base.metadata.create_all(duckdb_engine)
    table = cast(Table, _DuckDBRecord.__table__)
    first_id = uuid4()

    try:
        with duckdb_engine.begin() as conn:
            stmt = OnConflictUpsert.create_upsert(
                table=table,
                values={"id": first_id, "slug": "item-1", "payload": {"v": 1}},
                conflict_columns=["slug"],
                update_columns=["payload"],
                dialect_name="duckdb",
            )
            conn.execute(stmt)

            upsert_stmt = OnConflictUpsert.create_upsert(
                table=table,
                values={"id": uuid4(), "slug": "item-1", "payload": {"v": 2, "tags": ["a", "b"]}},
                conflict_columns=["slug"],
                update_columns=["payload"],
                dialect_name="duckdb",
            )
            conn.execute(upsert_stmt)

            row = conn.execute(select(table.c.id, table.c.slug, table.c.payload)).one()
            assert row[0] == first_id
            assert row[1] == "item-1"
            assert row[2] == {"v": 2, "tags": ["a", "b"]}
    finally:
        _Base.metadata.drop_all(duckdb_engine)

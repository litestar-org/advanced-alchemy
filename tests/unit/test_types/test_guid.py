"""Unit tests for GUID dialect behavior."""

from base64 import b64encode
from typing import Any, cast
from unittest.mock import MagicMock
from uuid import uuid4

from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.dialects.oracle import RAW as ORA_RAW
from sqlalchemy.engine import Dialect
from sqlalchemy.types import CHAR

from advanced_alchemy.types import GUID


def _oracle_dialect() -> Dialect:
    """Create an Oracle dialect instance for unit testing."""
    factory: Any = oracle.dialect
    return cast("Dialect", factory())


def test_guid_oracle_respects_binary_flag() -> None:
    """GUID on Oracle uses RAW(16) when binary=True and CHAR(32) when binary=False."""
    oracle_dialect = _oracle_dialect()
    raw_impl = GUID(binary=True).load_dialect_impl(oracle_dialect)
    char_impl = GUID(binary=False).load_dialect_impl(oracle_dialect)
    assert isinstance(raw_impl, ORA_RAW)
    assert isinstance(char_impl, CHAR)

    sample = uuid4()
    assert GUID(binary=True).process_bind_param(sample, oracle_dialect) == sample.bytes
    assert GUID(binary=False).process_bind_param(sample, oracle_dialect) == sample.hex
    assert GUID(binary=True).process_result_value(sample.bytes, oracle_dialect) == sample
    assert GUID(binary=False).process_result_value(sample.hex, oracle_dialect) == sample
    assert GUID(binary=False).process_result_value(sample.bytes, oracle_dialect) == sample


def test_guid_spanner_dialect_names() -> None:
    """GUID supports both 'spanner' and 'spanner+spanner' dialect names."""
    sample = uuid4()
    encoded = b64encode(sample.bytes).decode("ascii")
    for dialect_name in ("spanner", "spanner+spanner"):
        dialect = MagicMock(spec=Dialect)
        dialect.name = dialect_name
        assert GUID().process_bind_param(sample, dialect) == sample.bytes
        assert GUID().process_result_value(encoded, dialect) == sample


def test_guid_sqlite_round_trip_binary_and_hex() -> None:
    """GUID round-trips both binary and hex strings on SQLite."""
    sqlite_dialect = sqlite.dialect()
    sample = uuid4()
    assert GUID(binary=True).process_bind_param(sample, sqlite_dialect) == sample.bytes
    assert GUID(binary=False).process_bind_param(sample, sqlite_dialect) == sample.hex
    assert GUID(binary=True).process_result_value(sample.bytes, sqlite_dialect) == sample
    assert GUID(binary=False).process_result_value(sample.hex, sqlite_dialect) == sample


def test_postgresql_column_types_compile() -> None:
    """PostgreSQL compiles GUID, JsonB, Vector, and DateTimeUTC natively."""
    from sqlalchemy import Column, MetaData, Table
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    from advanced_alchemy.types import DateTimeUTC, JsonB, Vector

    dialect: Any = postgresql.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    table = Table(
        "pg_types_test",
        MetaData(),
        Column("id", GUID, primary_key=True),
        Column("payload", JsonB, nullable=False),
        Column("created_at", DateTimeUTC(fsp=6), nullable=False),
        Column("embedding", Vector(3), nullable=False),
    )
    import importlib.util

    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "id UUID NOT NULL" in ddl
    assert "payload JSONB NOT NULL" in ddl
    assert "created_at TIMESTAMP WITH TIME ZONE NOT NULL" in ddl
    if importlib.util.find_spec("pgvector") is not None:
        assert "embedding VECTOR(3) NOT NULL" in ddl
    else:
        assert "embedding JSON NOT NULL" in ddl


def test_sqlite_column_types_compile() -> None:
    """SQLite compiles GUID, JsonB, and BigIntIdentity column types."""
    from sqlalchemy import Column, MetaData, String, Table, insert
    from sqlalchemy.schema import CreateTable

    from advanced_alchemy.types import BigIntIdentity, JsonB

    dialect: Any = sqlite.dialect()  # type: ignore[no-untyped-call,unused-ignore]
    table = Table(
        "sqlite_types_test",
        MetaData(),
        Column("id", BigIntIdentity, primary_key=True),
        Column("external_id", GUID(binary=True), nullable=False),
        Column("hex_id", GUID(binary=False), nullable=False),
        Column("payload", JsonB, nullable=False),
        Column("slug", String(100), unique=True, index=True),
    )
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "id INTEGER NOT NULL" in ddl
    assert "external_id BINARY(16) NOT NULL" in ddl
    assert "hex_id CHAR(32) NOT NULL" in ddl
    assert "payload JSON NOT NULL" in ddl
    returning_sql = str(insert(table).values(slug="alpha").returning(table.c.id).compile(dialect=dialect))
    assert "RETURNING id" in returning_sql


def test_guid_static_cache_key_and_sqlite_compiled_cache_isolation() -> None:
    """GUID(binary=True) and GUID(binary=False) must not collide in SQLAlchemy's compiled cache."""
    from sqlalchemy import Column, Integer, MetaData, Table, create_engine, insert
    from sqlalchemy.pool import StaticPool

    t_bin = GUID(binary=True)
    t_hex = GUID(binary=False)

    assert t_bin._static_cache_key != t_hex._static_cache_key  # pyright: ignore[reportPrivateUsage]
    assert repr(t_bin) == "GUID(binary=True)"
    assert repr(t_hex) == "GUID(binary=False)"
    assert "_static_cache_key" not in t_bin.__dict__

    metadata = MetaData()
    tbl_bin = Table("guid_bin_iso", metadata, Column("id", Integer, primary_key=True), Column("val", GUID(binary=True)))
    tbl_hex = Table(
        "guid_hex_iso", metadata, Column("id", Integer, primary_key=True), Column("val", GUID(binary=False))
    )

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    sample = uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(insert(tbl_bin).values(id=1, val=sample))
            conn.execute(insert(tbl_hex).values(id=1, val=sample))
            raw_bin = conn.exec_driver_sql("SELECT val FROM guid_bin_iso WHERE id = 1").scalar_one()
            raw_hex = conn.exec_driver_sql("SELECT val FROM guid_hex_iso WHERE id = 1").scalar_one()
            assert raw_bin == sample.bytes
            assert isinstance(raw_bin, bytes)
            assert raw_hex == sample.hex
            assert isinstance(raw_hex, str)
    finally:
        engine.dispose()

"""Unit tests for cache serialization utilities."""

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import Column, LargeBinary, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from advanced_alchemy.cache.serializers import default_deserializer, default_serializer
from advanced_alchemy.utils.serialization import decode_json


class CacheBase(DeclarativeBase):
    """Declarative base for cache serializer tests."""


class CacheModel(CacheBase):
    """Model used to test cache serialization round-trips."""

    __tablename__ = "cache_model"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(length=50))
    created_at: Mapped[dt.datetime] = mapped_column()
    payload: Mapped[bytes] = mapped_column(LargeBinary())
    amount: Mapped[Decimal] = mapped_column(Numeric())


class OtherCacheModel(CacheBase):
    """Secondary model for mismatch tests."""

    __tablename__ = "other_cache_model"

    id: Mapped[int] = mapped_column(primary_key=True)


def test_default_serializer_plain_values_use_else_branch() -> None:
    """Test that plain int/str values go through the else branch (encode_complex_type returns None)."""

    class PlainModel(CacheBase):
        """Model with only plain-type columns."""

        __tablename__ = "plain_model"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(length=50))

    instance = PlainModel(id=42, name="test")
    data = default_serializer(instance)
    decoded = decode_json(data)

    # Plain int and str should be stored directly (else branch)
    assert decoded["id"] == 42
    assert decoded["name"] == "test"
    assert decoded["__aa_model__"] == "PlainModel"


def test_default_serializer_encodes_complex_types() -> None:
    """default_serializer should encode complex types and include metadata."""
    instance = CacheModel(
        id=1,
        name="alpha",
        created_at=dt.datetime(2025, 12, 14, 10, 30, 0),
        payload=b"\x00\xff",
        amount=Decimal("12.34"),
    )

    data = default_serializer(instance)
    decoded = decode_json(data)

    assert decoded["__aa_model__"] == "CacheModel"
    assert decoded["__aa_table__"] == "cache_model"
    assert decoded["created_at"] == {"__type__": "datetime", "value": "2025-12-14T10:30:00"}
    assert decoded["payload"] == {"__type__": "bytes", "value": "00ff"}
    assert decoded["amount"] == {"__type__": "decimal", "value": "12.34"}


def test_default_deserializer_roundtrip() -> None:
    """default_deserializer should restore decoded types and values."""
    instance = CacheModel(
        id=7,
        name="beta",
        created_at=dt.datetime(2025, 1, 1, 9, 0, 0),
        payload=b"\xaa\xbb",
        amount=Decimal("99.99"),
    )

    serialized = default_serializer(instance)
    restored = default_deserializer(serialized, CacheModel)

    assert isinstance(restored, CacheModel)
    assert restored.id == 7
    assert restored.name == "beta"
    assert restored.created_at == dt.datetime(2025, 1, 1, 9, 0, 0)
    assert restored.payload == b"\xaa\xbb"
    assert restored.amount == Decimal("99.99")


def test_default_deserializer_model_mismatch() -> None:
    """default_deserializer should reject mismatched model types."""
    instance = CacheModel(
        id=3,
        name="gamma",
        created_at=dt.datetime(2025, 6, 1, 12, 0, 0),
        payload=b"\x01",
        amount=Decimal("1.00"),
    )

    serialized = default_serializer(instance)

    with pytest.raises(ValueError, match="Cannot deserialize CacheModel data as OtherCacheModel"):
        default_deserializer(serialized, OtherCacheModel)


def test_default_serializer_invalidates_mapper_cache_on_add_property() -> None:
    """Verify default_serializer picks up columns appended via mapper.add_property."""

    class _LocalBase(DeclarativeBase):
        pass

    class _DynamicModel(_LocalBase):
        __tablename__ = "cache_serializer_dynamic_model"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    initial = _DynamicModel(id=1, name="alpha")
    assert default_deserializer(default_serializer(initial), _DynamicModel).name == "alpha"

    extra_col: Column[str] = Column("extra", String(20))
    _DynamicModel.__table__.append_column(extra_col)
    _DynamicModel.__mapper__.add_property("extra", extra_col)

    updated = _DynamicModel(id=2, name="beta", extra="v2")  # type: ignore[call-arg]
    restored = default_deserializer(default_serializer(updated), _DynamicModel)
    assert restored.extra == "v2"


def test_default_deserializer_accepts_str_and_escaped_marker_payloads() -> None:
    """Verify default_deserializer decodes string payloads and JSON-escaped typed markers."""
    model = CacheModel(
        id=1, name="alpha", amount=Decimal("12.34"), created_at=dt.datetime(2025, 1, 2, tzinfo=dt.timezone.utc)
    )
    raw_bytes = default_serializer(model)
    assert default_deserializer(raw_bytes.decode("utf-8"), CacheModel).amount == Decimal("12.34")  # type: ignore[arg-type]
    escaped = raw_bytes.replace(b'"__type__"', b'"\\u005f\\u005ftype\\u005f\\u005f"')
    assert default_deserializer(escaped, CacheModel).amount == Decimal("12.34")


def test_aliased_columns_cache_serializer_all_four_shapes() -> None:
    """default_serializer and default_deserializer preserve all four aliased column/key shapes."""
    from typing import Any

    from sqlalchemy import Integer

    class _Base(DeclarativeBase):
        pass

    class AliasedValName(_Base):
        __tablename__ = "cache_alias_val_name"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        title_attr: Mapped[str] = mapped_column("db_title", String(50))

    class AliasedValKey(_Base):
        __tablename__ = "cache_alias_val_key"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        title_attr: Mapped[str] = mapped_column("db_title", String(50), key="col_key_title")

    class AliasedPKName(_Base):
        __tablename__ = "cache_alias_pk_name"
        item_id: Mapped[int] = mapped_column("db_id", Integer, primary_key=True)
        title_attr: Mapped[str] = mapped_column("db_title", String(50))

    class AliasedPKKey(_Base):
        __tablename__ = "cache_alias_pk_key"
        item_id: Mapped[int] = mapped_column("db_id", Integer, primary_key=True, key="col_key_id")
        title_attr: Mapped[str] = mapped_column("db_title", String(50), key="col_key_title")

    shapes: list[tuple[type[Any], str]] = [
        (AliasedValName, "id"),
        (AliasedValKey, "id"),
        (AliasedPKName, "item_id"),
        (AliasedPKKey, "item_id"),
    ]
    for model_cls, pk_attr in shapes:
        instance = model_cls(**{pk_attr: 2, "title_attr": "v2-cached"})
        encoded = default_serializer(instance)
        decoded = default_deserializer(encoded, model_cls)
        assert getattr(decoded, pk_attr) == 2
        assert decoded.title_attr == "v2-cached"

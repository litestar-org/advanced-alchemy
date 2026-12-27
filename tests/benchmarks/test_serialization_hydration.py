"""Serialization, schema conversion, and model hydration benchmarks."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, cast

import msgspec
import pytest
from pydantic import BaseModel
from pytest_codspeed import BenchmarkFixture
from sqlalchemy import Row, select
from sqlalchemy.orm import Session
from typing_extensions import TypedDict

from advanced_alchemy.cache.serializers import default_deserializer, default_serializer
from advanced_alchemy.repository._hydration import model_from_dict, partial_model_from_dict
from advanced_alchemy.service._util import ResultConverter
from advanced_alchemy.utils.dataclass import Empty
from advanced_alchemy.utils.serialization import decode_json, encode_json
from advanced_alchemy.utils.text import camelize, slugify
from tests.benchmarks.conftest import BenchAliasedItem, BenchAuthor, BenchBook

pytestmark = pytest.mark.benchmark


@dataclass
class AuthorDataclass:
    id: int
    name: str
    bio: str | None = None
    tags: list[str] = field(default_factory=list)


class AuthorStruct(msgspec.Struct):
    id: int
    name: str
    bio: str | None = None
    tags: list[str] = msgspec.field(default_factory=list)


class AuthorPydantic(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    bio: str | None = None


class BookTD(TypedDict):
    id: int
    title: str


class AuthorWithBooksTD(TypedDict):
    id: int
    name: str
    books: list[BookTD]


def _make_sample_author() -> BenchAuthor:
    now = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.timezone.utc)
    author = BenchAuthor(id=1, name="Ada Lovelace", bio="Analytical Engine pioneer", created_at=now, updated_at=now)
    author.books = [
        BenchBook(id=1, title="Notes on the Analytical Engine", author_id=1, published_at=now),
        BenchBook(id=2, title="Computing Machinery", author_id=1, published_at=now),
    ]
    return author


def test_bench_encode_decode_json_str(benchmark: BenchmarkFixture) -> None:
    payload = [
        {"id": i, "name": f"Author {i}", "active": True, "score": i * 1.5, "tags": ["sql", "alchemy"]}
        for i in range(50)
    ]

    def round_trip() -> Any:
        encoded = encode_json(payload)
        return decode_json(encoded)

    result = benchmark(round_trip)
    assert len(result) == 50


def test_bench_encode_json_as_bytes_repeated(benchmark: BenchmarkFixture) -> None:
    """Encode repeatedly because one call is so short that runner cache differences dominate the result."""
    payload = {"id": 42, "name": "Advanced Alchemy", "items": list(range(100))}

    def encode_repeatedly() -> bytes:
        for _ in range(499):
            encode_json(payload, as_bytes=True)
        return encode_json(payload, as_bytes=True)

    result = benchmark(encode_repeatedly)
    assert isinstance(result, bytes)


def test_bench_to_schema_dataclass_batch(benchmark: BenchmarkFixture) -> None:
    converter = ResultConverter()
    authors = [BenchAuthor(id=i, name=f"Author {i}", bio=f"Bio {i}") for i in range(1, 51)]

    result = benchmark(converter.to_schema, authors, schema_type=AuthorDataclass)
    assert len(result.items) == 50


def test_bench_to_schema_msgspec_struct_batch(benchmark: BenchmarkFixture) -> None:
    converter = ResultConverter()
    authors = [BenchAuthor(id=i, name=f"Author {i}", bio=f"Bio {i}") for i in range(1, 51)]

    result = benchmark(converter.to_schema, authors, schema_type=AuthorStruct)
    assert len(result.items) == 50


def test_bench_to_schema_nested_typeddict(benchmark: BenchmarkFixture) -> None:
    converter = ResultConverter()
    author = _make_sample_author()

    result = benchmark(converter.to_schema, author, schema_type=AuthorWithBooksTD)
    assert result["name"] == "Ada Lovelace"
    assert len(result["books"]) == 2


def test_bench_to_schema_single_row(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    converter = ResultConverter()
    row = cast(
        "Row[Any]", bench_session.execute(select(BenchAuthor.id, BenchAuthor.name, BenchAuthor.bio).limit(1)).one()
    )

    result = benchmark(lambda: converter.to_schema(row, schema_type=AuthorPydantic))
    assert result.id == 1


def test_bench_model_from_dict_and_partial(benchmark: BenchmarkFixture) -> None:
    payload = {"id": 10, "name": "Grace Hopper", "bio": "Compiler pioneer"}
    partial_payload: dict[str, Any] = {"name": "Grace Hopper", "bio": Empty}

    def hydrate() -> tuple[BenchAuthor, BenchAuthor]:
        full = model_from_dict(BenchAuthor, **payload)
        partial = partial_model_from_dict(BenchAuthor, **partial_payload)
        return full, partial

    full, partial = benchmark(hydrate)
    assert full.name == "Grace Hopper"
    assert partial.name == "Grace Hopper"


def test_bench_cache_serializer_aliased_roundtrip(benchmark: BenchmarkFixture) -> None:
    item = BenchAliasedItem(item_id=7, title="SQLAlchemy 2.1 Guide", category="guides")

    def round_trip() -> BenchAliasedItem:
        raw = default_serializer(item)
        return default_deserializer(raw, BenchAliasedItem)

    restored = benchmark(round_trip)
    assert restored.item_id == 7
    assert restored.title == "SQLAlchemy 2.1 Guide"


def test_bench_slugify_and_camelize_ascii(benchmark: BenchmarkFixture) -> None:
    inputs = [
        "Advanced Alchemy SQLAlchemy 2.1 Release Candidate",
        "sql_alchemy_async_repository_service",
        "Fast ASCII Slug Generation Benchmark",
    ]

    def run() -> list[tuple[str, str]]:
        return [(slugify(text), camelize(text)) for text in inputs]

    out = benchmark(run)
    assert len(out) == 3

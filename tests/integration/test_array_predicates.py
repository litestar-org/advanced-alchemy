"""Collection predicates on dialects that bind the whole list as one array parameter."""

import datetime as dt
import enum
from collections.abc import AsyncGenerator, Generator
from typing import Any

import pytest
from sqlalchemy import Engine, String
from sqlalchemy import Enum as SQLAEnum
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from advanced_alchemy import base, mixins
from advanced_alchemy.filters import InCollectionFilter, NotInCollectionFilter
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository
from advanced_alchemy.types import DateTimeUTC

pytestmark = [pytest.mark.integration]

_array_registry = base.create_registry()


class _ArrayPredicateBase(mixins.UUIDPrimaryKey, base.CommonTableAttributes, DeclarativeBase):
    registry = _array_registry


FIELDS = ("id", "num", "name", "day", "happened_at", "color")
BASE_TIME = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)


class ArrayPredicateColor(enum.Enum):
    RED = "red"
    GREEN = "green"
    BLUE = "blue"


class ArrayPredicateItem(_ArrayPredicateBase):
    __tablename__ = "array_predicate_item"

    num: Mapped[int]
    name: Mapped[str] = mapped_column(String(20))
    day: Mapped[dt.date]
    happened_at: Mapped[dt.datetime] = mapped_column(DateTimeUTC(timezone=True))
    color: Mapped[ArrayPredicateColor] = mapped_column(SQLAEnum(ArrayPredicateColor, name="array_predicate_color"))


class ItemSyncRepository(SQLAlchemySyncRepository[ArrayPredicateItem]):
    model_type = ArrayPredicateItem


class ItemAsyncRepository(SQLAlchemyAsyncRepository[ArrayPredicateItem]):
    model_type = ArrayPredicateItem


def _make_items() -> list[ArrayPredicateItem]:
    return [
        ArrayPredicateItem(
            num=index,
            name=name,
            day=BASE_TIME.date() + dt.timedelta(days=index),
            happened_at=BASE_TIME + dt.timedelta(hours=index),
            color=color,
        )
        for index, (name, color) in enumerate(zip("abc", ArrayPredicateColor))
    ]


def _names(items: Any) -> list[str]:
    return sorted(item.name for item in items)


def _skip_unless_array_dialect(dialect_name: str) -> None:
    if dialect_name not in (SQLAlchemySyncRepository.prefer_any_dialects or ()):
        pytest.skip(f"{dialect_name} uses IN (...) for collection predicates")


@pytest.fixture()
def item_session(engine: Engine) -> Generator[Session, None, None]:
    _skip_unless_array_dialect(engine.dialect.name)
    table = ArrayPredicateItem.__table__
    table.drop(engine, checkfirst=True)  # type: ignore[attr-defined]
    table.create(engine)  # type: ignore[attr-defined]
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        table.drop(engine, checkfirst=True)  # type: ignore[attr-defined]


@pytest.fixture()
async def item_async_session(async_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    _skip_unless_array_dialect(async_engine.dialect.name)
    table = ArrayPredicateItem.__table__
    async with async_engine.begin() as conn:
        await conn.run_sync(table.drop, checkfirst=True)  # type: ignore[attr-defined]
        await conn.run_sync(table.create)  # type: ignore[attr-defined]
    try:
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session
    finally:
        async with async_engine.begin() as conn:
            await conn.run_sync(table.drop, checkfirst=True)  # type: ignore[attr-defined]


def test_sync_array_predicates(item_session: Session) -> None:
    repo = ItemSyncRepository(session=item_session)
    assert repo._prefer_any is True
    items = repo.add_many(_make_items(), auto_commit=True)

    for field in FIELDS:
        values = [getattr(item, field) for item in items[:2]]
        assert _names(repo.list(InCollectionFilter(field, values))) == ["a", "b"], field
        assert _names(repo.list(NotInCollectionFilter(field, values))) == ["c"], field

    text_ids = [str(items[0].id)]
    assert _names(repo.list(InCollectionFilter("id", text_ids))) == ["a"]
    assert _names(repo.list(NotInCollectionFilter("id", text_ids))) == ["b", "c"]

    upserted = repo.upsert_many(
        [
            ArrayPredicateItem(
                id=items[0].id, num=10, name="a", day=items[0].day, happened_at=BASE_TIME, color=items[0].color
            )
        ],
        match_fields=["name"],
        auto_commit=True,
    )
    assert [(item.name, item.num) for item in upserted] == [("a", 10)]

    assert _names(repo.delete_many([items[0].id, items[1].id], auto_commit=True)) == ["a", "b"]
    assert _names(repo.list()) == ["c"]


async def test_async_array_predicates(item_async_session: AsyncSession) -> None:
    repo = ItemAsyncRepository(session=item_async_session)
    assert repo._prefer_any is True
    items = await repo.add_many(_make_items(), auto_commit=True)

    for field in FIELDS:
        values = [getattr(item, field) for item in items[:2]]
        assert _names(await repo.list(InCollectionFilter(field, values))) == ["a", "b"], field
        assert _names(await repo.list(NotInCollectionFilter(field, values))) == ["c"], field

    text_ids = [str(items[0].id)]
    assert _names(await repo.list(InCollectionFilter("id", text_ids))) == ["a"]
    assert _names(await repo.list(NotInCollectionFilter("id", text_ids))) == ["b", "c"]

    upserted = await repo.upsert_many(
        [
            ArrayPredicateItem(
                id=items[0].id, num=10, name="a", day=items[0].day, happened_at=BASE_TIME, color=items[0].color
            )
        ],
        match_fields=["name"],
        auto_commit=True,
    )
    assert [(item.name, item.num) for item in upserted] == [("a", 10)]

    assert _names(await repo.delete_many([items[0].id, items[1].id], auto_commit=True)) == ["a", "b"]
    assert _names(await repo.list()) == ["c"]

"""Shared SQLite fixtures and models for CodSpeed benchmarks."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator

import pytest
from sqlalchemy import ForeignKey, Integer, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from advanced_alchemy._listeners import SyncFileObjectListener, touch_updated_timestamp
from advanced_alchemy.base import CommonTableAttributes
from advanced_alchemy.mixins import AuditColumns, BigIntPrimaryKey
from advanced_alchemy.types import DateTimeUTC


class BenchBase(CommonTableAttributes, DeclarativeBase):
    """Isolated declarative base for benchmarks."""


class BenchAuthor(BenchBase, BigIntPrimaryKey, AuditColumns):
    """Audited benchmark author model."""

    __tablename__ = "bench_authors"

    name: Mapped[str] = mapped_column(String(120))
    bio: Mapped[str | None] = mapped_column(String(255), default=None)
    books: Mapped[list[BenchBook]] = relationship(back_populates="author", lazy="selectin")


class BenchBook(BenchBase, BigIntPrimaryKey):
    """Benchmark book model with foreign key and UTC timestamp."""

    __tablename__ = "bench_books"

    title: Mapped[str] = mapped_column(String(160))
    author_id: Mapped[int] = mapped_column(ForeignKey("bench_authors.id"))
    published_at: Mapped[dt.datetime] = mapped_column(DateTimeUTC(timezone=True))
    author: Mapped[BenchAuthor] = relationship(back_populates="books")


class BenchAliasedItem(BenchBase):
    """Benchmark model with aliased DB column names for upsert/cache benchmarks."""

    __tablename__ = "bench_aliased_items"

    item_id: Mapped[int] = mapped_column("db_id", Integer, primary_key=True)
    title: Mapped[str] = mapped_column("db_title", String(120))
    category: Mapped[str] = mapped_column("db_category", String(60), default="general")


BENCH_ROW_COUNT = 200


@pytest.fixture(scope="module")
def bench_session() -> Iterator[Session]:
    """Yield a seeded in-memory SQLite session for read/filter/upsert benchmarks."""
    engine = create_engine("sqlite:///:memory:")
    BenchBase.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    base_time = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)

    with session_factory() as session:
        authors = [
            BenchAuthor(
                id=i,
                name=f"Author {i:03d}",
                bio=f"Biography for author {i:03d}",
                created_at=base_time + dt.timedelta(minutes=i),
                updated_at=base_time + dt.timedelta(minutes=i),
            )
            for i in range(1, BENCH_ROW_COUNT + 1)
        ]
        books = [
            BenchBook(
                id=i,
                title=f"Book Title {i:03d}",
                author_id=((i - 1) % BENCH_ROW_COUNT) + 1,
                published_at=base_time + dt.timedelta(hours=i),
            )
            for i in range(1, BENCH_ROW_COUNT + 1)
        ]
        aliased_items = [
            BenchAliasedItem(item_id=i, title=f"Item {i:03d}", category="books" if i % 2 == 0 else "guides")
            for i in range(1, 51)
        ]
        session.add_all(authors)
        session.add_all(books)
        session.add_all(aliased_items)
        session.commit()
        session.expunge_all()
        yield session

    engine.dispose()


@pytest.fixture(scope="module")
def listener_session() -> Iterator[Session]:
    """Yield a seeded in-memory SQLite session with audit/file listeners wired."""
    from sqlalchemy import event

    engine = create_engine("sqlite:///:memory:")
    BenchBase.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    for event_name, listener_fn in (
        ("before_flush", SyncFileObjectListener.before_flush),
        ("after_commit", SyncFileObjectListener.after_commit),
        ("after_rollback", SyncFileObjectListener.after_rollback),
        ("before_flush", touch_updated_timestamp),
    ):
        if not event.contains(session_factory, event_name, listener_fn):
            event.listen(session_factory, event_name, listener_fn)

    base_time = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
    with session_factory() as session:
        session.add(
            BenchAuthor(
                id=1,
                name="Listener Author",
                bio="Initial bio",
                created_at=base_time,
                updated_at=base_time,
            )
        )
        session.add(BenchAliasedItem(item_id=1, title="Plain Item", category="general"))
        session.commit()
        yield session

    engine.dispose()

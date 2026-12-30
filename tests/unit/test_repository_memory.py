"""Unit tests for in-memory mock repositories."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any, Optional, cast
from unittest.mock import AsyncMock, MagicMock, create_autospec

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    ColumnElement,
    Dialect,
    ForeignKey,
    Integer,
    Select,
    Table,
    create_engine,
    literal,
    select,
)
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.ext.declarative import AbstractConcreteBase, ConcreteBase
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, WriteOnlyMapped, mapped_column, relationship

from advanced_alchemy.exceptions import DuplicateKeyError, IntegrityError, MultipleResultsFoundError
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository
from advanced_alchemy.repository._util import DEFAULT_ERROR_MESSAGE_TEMPLATES
from advanced_alchemy.repository.memory import (
    SQLAlchemyAsyncMockRepository,
    SQLAlchemySyncMockRepository,
)
from advanced_alchemy.repository.memory.base import InMemoryFilterEvaluator, InMemoryStore, MockDialect


def _make_async_session() -> AsyncSession:
    session = cast("AsyncSession", create_autospec(AsyncSession, instance=True))
    engine = cast("AsyncEngine", create_autospec(AsyncEngine, instance=True))
    engine.dialect.name = "mock"
    session.bind = engine
    session.get_bind.return_value = engine
    return session


def _make_sync_session() -> Session:
    session = cast("Session", create_autospec(Session, instance=True))
    session.bind = cast("Any", create_autospec(object, instance=True))
    return session


def test_async_mock_repository_error_messages_isolated() -> None:
    class BaseRepo(SQLAlchemyAsyncMockRepository[Any]):
        model_type = object

    class RepoA(BaseRepo):
        error_messages = {"not_found": "Async Repo A"}

    class RepoB(BaseRepo):
        error_messages = {"not_found": "Async Repo B"}

    repo_a_first = RepoA(session=_make_async_session())
    repo_b = RepoB(session=_make_async_session())
    repo_a_second = RepoA(session=_make_async_session())

    assert repo_a_first.error_messages is not DEFAULT_ERROR_MESSAGE_TEMPLATES
    assert repo_a_first.error_messages is not repo_b.error_messages
    assert repo_a_first.error_messages["not_found"] == "Async Repo A"
    assert repo_b.error_messages["not_found"] == "Async Repo B"
    assert repo_a_second.error_messages["not_found"] == "Async Repo A"
    assert DEFAULT_ERROR_MESSAGE_TEMPLATES["not_found"] == "The requested resource was not found"


def test_async_mock_repository_instance_override_does_not_mutate_class() -> None:
    class Repo(SQLAlchemyAsyncMockRepository[Any]):
        model_type = object
        error_messages = {"other": "default other"}

    repo_custom = Repo(session=_make_async_session(), error_messages={"other": "custom other"})
    repo_plain = Repo(session=_make_async_session())

    assert repo_custom.error_messages["other"] == "custom other"
    assert repo_plain.error_messages["other"] == "default other"
    assert Repo.error_messages["other"] == "default other"


def test_sync_mock_repository_error_messages_isolated() -> None:
    class BaseRepo(SQLAlchemySyncMockRepository[Any]):
        model_type = object

    class RepoA(BaseRepo):
        error_messages = {"not_found": "Sync Repo A"}

    class RepoB(BaseRepo):
        error_messages = {"not_found": "Sync Repo B"}

    repo_a_first = RepoA(session=_make_sync_session())
    repo_b = RepoB(session=_make_sync_session())
    repo_a_second = RepoA(session=_make_sync_session())

    assert repo_a_first.error_messages is not DEFAULT_ERROR_MESSAGE_TEMPLATES
    assert repo_a_first.error_messages is not repo_b.error_messages
    assert repo_a_first.error_messages["not_found"] == "Sync Repo A"
    assert repo_b.error_messages["not_found"] == "Sync Repo B"
    assert repo_a_second.error_messages["not_found"] == "Sync Repo A"


def test_sync_mock_repository_instance_override_does_not_mutate_class() -> None:
    class Repo(SQLAlchemySyncMockRepository[Any]):
        model_type = object
        error_messages = {"duplicate_key": "sync default"}

    repo_custom = Repo(session=_make_sync_session(), error_messages={"duplicate_key": "custom sync"})
    repo_plain = Repo(session=_make_sync_session())

    assert repo_custom.error_messages["duplicate_key"] == "custom sync"
    assert repo_plain.error_messages["duplicate_key"] == "sync default"
    assert Repo.error_messages["duplicate_key"] == "sync default"


class LiteralBase(DeclarativeBase):
    """Isolated metadata for predicate parity."""


class LiteralRow(LiteralBase):
    """Nullable boolean values exercise SQL literal semantics."""

    __tablename__ = "literal_row"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean)


@pytest.mark.parametrize(
    "predicate",
    [
        LiteralRow.enabled == True,  # noqa: E712
        LiteralRow.enabled == False,  # noqa: E712
        LiteralRow.enabled != True,  # noqa: E712
        LiteralRow.enabled != False,  # noqa: E712
        LiteralRow.enabled.is_(True),
        LiteralRow.enabled.is_(False),
        LiteralRow.enabled.is_not(True),
        LiteralRow.enabled.is_not(False),
        LiteralRow.enabled == literal(None),
        LiteralRow.enabled != literal(None),
        LiteralRow.enabled < literal(None),
        LiteralRow.enabled.is_(None),
        LiteralRow.enabled.is_not(None),
    ],
)
def test_mock_literal_predicates_match_sqlite(predicate: ColumnElement[bool]) -> None:
    """Mock filtering selects the same rows as SQLite for true, false, and null."""
    engine = create_engine("sqlite:///:memory:")
    LiteralBase.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            rows = [LiteralRow(id=1, enabled=True), LiteralRow(id=2, enabled=False), LiteralRow(id=3, enabled=None)]
            session.add_all(rows)
            session.commit()
            expected = list(session.scalars(select(LiteralRow.id).where(predicate).order_by(LiteralRow.id)))
            actual = [row.id for row in rows if InMemoryFilterEvaluator.evaluate_sql_expression(row, predicate) is True]
            assert actual == expected
    finally:
        engine.dispose()


class MultipleBase(DeclarativeBase):
    pass


class MultipleItem(MultipleBase):
    __tablename__ = "multiple_results_item"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    group: Mapped[int]


class AsyncSqlRepo(SQLAlchemyAsyncRepository[MultipleItem]):
    model_type = MultipleItem


class SyncSqlRepo(SQLAlchemySyncRepository[MultipleItem]):
    model_type = MultipleItem


class AsyncMockRepo(SQLAlchemyAsyncMockRepository[MultipleItem]):
    model_type = MultipleItem


class SyncMockRepo(SQLAlchemySyncMockRepository[MultipleItem]):
    model_type = MultipleItem


def _multiple_items() -> list[MultipleItem]:
    return [
        MultipleItem(id=1, name="a", group=1),
        MultipleItem(id=2, name="b", group=1),
        MultipleItem(id=3, name="c", group=2),
    ]


@pytest.fixture
def sync_repos() -> Iterator[tuple[SyncSqlRepo, SyncMockRepo]]:
    engine = create_engine("sqlite://")
    MultipleBase.metadata.create_all(engine)
    SyncMockRepo.__database_clear__()
    with Session(engine) as session:
        sql_repo = SyncSqlRepo(session=session)
        mock_repo = SyncMockRepo(session=MagicMock(spec=Session, bind=MagicMock()))
        sql_repo.add_many(_multiple_items())
        mock_repo.add_many(_multiple_items())
        yield sql_repo, mock_repo
    SyncMockRepo.__database_clear__()
    engine.dispose()


@pytest.fixture
async def async_repos() -> AsyncIterator[tuple[AsyncSqlRepo, AsyncMockRepo]]:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(MultipleBase.metadata.create_all)
    AsyncMockRepo.__database_clear__()
    async with AsyncSession(engine) as session:
        sql_repo = AsyncSqlRepo(session=session)
        mock_repo = AsyncMockRepo(session=AsyncMock(spec=AsyncSession, bind=MagicMock()))
        await sql_repo.add_many(_multiple_items())
        await mock_repo.add_many(_multiple_items())
        yield sql_repo, mock_repo
    AsyncMockRepo.__database_clear__()
    await engine.dispose()


async def test_async_get_one_or_none_with_several_matches(
    async_repos: tuple[AsyncSqlRepo, AsyncMockRepo],
) -> None:
    for repo in async_repos:
        with pytest.raises(MultipleResultsFoundError):
            await repo.get_one_or_none(group=1)


async def test_async_get_one_with_several_matches(async_repos: tuple[AsyncSqlRepo, AsyncMockRepo]) -> None:
    for repo in async_repos:
        with pytest.raises(MultipleResultsFoundError):
            await repo.get_one(group=1)


def test_sync_get_one_or_none_with_several_matches(sync_repos: tuple[SyncSqlRepo, SyncMockRepo]) -> None:
    for repo in sync_repos:
        with pytest.raises(MultipleResultsFoundError):
            repo.get_one_or_none(group=1)


def test_sync_get_one_with_several_matches(sync_repos: tuple[SyncSqlRepo, SyncMockRepo]) -> None:
    for repo in sync_repos:
        with pytest.raises(MultipleResultsFoundError):
            repo.get_one(group=1)


async def test_async_single_and_missing_matches_are_unchanged(
    async_repos: tuple[AsyncSqlRepo, AsyncMockRepo],
) -> None:
    for repo in async_repos:
        found = await repo.get_one_or_none(name="c")
        assert found is not None
        assert found.id == 3
        assert await repo.get_one_or_none(name="missing") is None


@pytest.mark.parametrize(
    ("repo_cls", "session_factory"),
    [
        (AsyncMockRepo, lambda: AsyncMock(spec=AsyncSession, bind=MagicMock())),
        (SyncMockRepo, lambda: MagicMock(spec=Session, bind=MagicMock())),
    ],
)
def test_mock_repository_dialect_is_lightweight_and_isolated(
    repo_cls: type[Any],
    session_factory: Any,
) -> None:
    repo_a = repo_cls(session=session_factory())
    repo_b = repo_cls(session=session_factory())

    assert isinstance(repo_a._dialect, Dialect)
    assert isinstance(repo_a._dialect, MockDialect)
    assert repo_a._dialect.name == "mock"
    assert repo_a._dialect.delete_returning is False
    assert repo_a._dialect is not repo_b._dialect

    repo_a._dialect.name = "postgresql"
    assert repo_b._dialect.name == "mock"
    assert MockDialect.name == "mock"


@pytest.mark.parametrize(
    ("base_cls", "mapped_repo_cls", "session_factory"),
    [
        (SQLAlchemyAsyncMockRepository, AsyncMockRepo, lambda: AsyncMock(spec=AsyncSession, bind=MagicMock())),
        (SQLAlchemySyncMockRepository, SyncMockRepo, lambda: MagicMock(spec=Session, bind=MagicMock())),
    ],
)
def test_mock_repository_statement_initialization(
    base_cls: type[Any],
    mapped_repo_cls: type[Any],
    session_factory: Any,
) -> None:
    mapped_repo = mapped_repo_cls(session=session_factory())
    assert isinstance(mapped_repo.statement, Select)
    assert MultipleItem.__table__ in mapped_repo.statement.get_final_froms()

    custom_stmt = select(MultipleItem).where(MultipleItem.group == 1)
    custom_repo = mapped_repo_cls(session=session_factory(), statement=custom_stmt)
    assert custom_repo.statement is custom_stmt

    class UnmappedRepo(base_cls):  # type: ignore[misc]
        model_type = object

    unmapped_repo = UnmappedRepo(session=session_factory())
    assert isinstance(unmapped_repo.statement, Select)
    assert unmapped_repo.statement.get_final_froms() == []


@pytest.fixture
def clear_mock_databases() -> Iterator[None]:
    SQLAlchemyAsyncMockRepository.__database_clear__()
    SQLAlchemySyncMockRepository.__database_clear__()
    yield
    SQLAlchemyAsyncMockRepository.__database_clear__()
    SQLAlchemySyncMockRepository.__database_clear__()


async def _add_item(repo: Any, item: Any, *, is_async: bool) -> Any:
    if is_async:
        return await repo.add(item)
    return repo.add(item)


async def _call_repo(repo: Any, method: str, *args: Any, is_async: bool, **kwargs: Any) -> Any:
    result = getattr(repo, method)(*args, **kwargs)
    if is_async:
        return await result
    return result


def _make_mock_repo(model_type: type[Any], *, is_async: bool) -> Any:
    if is_async:
        return SQLAlchemyAsyncMockRepository(session=_make_async_session(), model_type=model_type)
    return SQLAlchemySyncMockRepository(session=_make_sync_session(), model_type=model_type)


def test_in_memory_store_duplicate_add_still_raises_key_error() -> None:
    store: InMemoryStore[str] = InMemoryStore()
    store.add("alpha")

    with pytest.raises(KeyError):
        store.add("alpha")


async def test_async_duplicate_add_matches_sql_repository(
    async_repos: tuple[AsyncSqlRepo, AsyncMockRepo],
) -> None:
    for repo in async_repos:
        with pytest.raises(DuplicateKeyError) as exc_info:
            await repo.add(MultipleItem(id=1, name="duplicate", group=1))
        assert isinstance(exc_info.value, IntegrityError)

    _, mock_repo = async_repos
    stored = await mock_repo.get(1)
    assert stored.name == "a"
    assert await mock_repo.count() == 3


def test_sync_duplicate_add_matches_sql_repository(
    sync_repos: tuple[SyncSqlRepo, SyncMockRepo],
) -> None:
    for repo in sync_repos:
        with pytest.raises(DuplicateKeyError) as exc_info:
            repo.add(MultipleItem(id=1, name="duplicate", group=1))
        assert isinstance(exc_info.value, IntegrityError)

    _, mock_repo = sync_repos
    stored = mock_repo.get(1)
    assert stored.name == "a"
    assert mock_repo.count() == 3


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_duplicate_add_composite_pk_and_add_many(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Membership(Base):
        __tablename__ = "memberships"

        user_id: Mapped[int] = mapped_column(primary_key=True)
        role_id: Mapped[int] = mapped_column(primary_key=True)
        label: Mapped[str]

    repo = _make_mock_repo(Membership, is_async=is_async)
    await _add_item(repo, Membership(user_id=1, role_id=2, label="original"), is_async=is_async)

    with pytest.raises(DuplicateKeyError):
        await _add_item(repo, Membership(user_id=1, role_id=2, label="duplicate"), is_async=is_async)

    stored = await _call_repo(repo, "get", (1, 2), is_async=is_async)
    assert stored.label == "original"

    with pytest.raises(DuplicateKeyError):
        await _call_repo(
            repo,
            "add_many",
            [
                Membership(user_id=1, role_id=3, label="new"),
                Membership(user_id=1, role_id=3, label="dup-in-batch"),
            ],
            is_async=is_async,
        )
    # Mock add_many inserts per item without a transaction, so the first new item remains stored.
    assert await _call_repo(repo, "count", is_async=is_async) == 2


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_duplicate_pk_from_column_default_raises(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class ConstantPkItem(Base):
        __tablename__ = "constant_pk_items"

        id: Mapped[int] = mapped_column(primary_key=True, default=1)
        name: Mapped[str]

    repo = _make_mock_repo(ConstantPkItem, is_async=is_async)
    first = await _add_item(repo, ConstantPkItem(name="first"), is_async=is_async)
    assert first.id == 1

    with pytest.raises(DuplicateKeyError):
        await _add_item(repo, ConstantPkItem(name="second"), is_async=is_async)
    assert await _call_repo(repo, "count", is_async=is_async) == 1


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_does_not_mask_unrelated_key_error_from_default(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    def _broken_default() -> str:
        config: dict[str, str] = {}
        return config["missing_config_key"]

    class BrokenDefaultItem(Base):
        __tablename__ = "broken_default_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        value: Mapped[str] = mapped_column(default=_broken_default)

    repo = _make_mock_repo(BrokenDefaultItem, is_async=is_async)

    with pytest.raises(KeyError, match="missing_config_key"):
        await _add_item(repo, BrokenDefaultItem(id=1), is_async=is_async)
    assert await _call_repo(repo, "count", is_async=is_async) == 0


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_does_not_mask_internal_key_error_and_rolls_back(
    clear_mock_databases: None,
    monkeypatch: pytest.MonkeyPatch,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "rollback_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "rollback_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("rollback_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children")

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    child_repo = _make_mock_repo(Child, is_async=is_async)

    def _raise_internal_key_error(data: Any) -> None:
        if isinstance(data, Child):
            msg = "internal_lookup_failure"
            raise KeyError(msg)

    monkeypatch.setattr(parent_repo.__database__, "_set_relationships_for_fks", _raise_internal_key_error)

    with pytest.raises(KeyError, match="internal_lookup_failure"):
        await _add_item(parent_repo, Parent(id=1, children=[Child(id=10)]), is_async=is_async)

    assert await _call_repo(parent_repo, "count", is_async=is_async) == 0
    assert await _call_repo(child_repo, "count", is_async=is_async) == 0


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_duplicate_root_preserves_cascaded_and_parent_state(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "state_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "state_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("state_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children")

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    child_repo = _make_mock_repo(Child, is_async=is_async)

    parent = await _add_item(parent_repo, Parent(id=1, name="original"), is_async=is_async)
    child = await _add_item(child_repo, Child(id=10, name="first", parent_id=1), is_async=is_async)
    assert child.parent is parent
    assert parent.children == [child]

    # Duplicate root Parent with a new cascaded Child must fail without storing Child(id=20).
    with pytest.raises(DuplicateKeyError):
        await _add_item(
            parent_repo,
            Parent(id=1, name="duplicate", children=[Child(id=20, name="orphan")]),
            is_async=is_async,
        )
    assert await _call_repo(parent_repo, "count", is_async=is_async) == 1
    assert await _call_repo(child_repo, "count", is_async=is_async) == 1
    assert await _call_repo(child_repo, "get_or_none", 20, is_async=is_async) is None

    # Duplicate Child with parent_id must fail without mutating parent.children via back_populates.
    with pytest.raises(DuplicateKeyError):
        await _add_item(child_repo, Child(id=10, name="dup-child", parent_id=1), is_async=is_async)
    assert parent.children == [child]
    assert (await _call_repo(child_repo, "get", 10, is_async=is_async)).name == "first"


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_cascaded_existing_relations_and_upsert_still_succeed(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "cascade_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "cascade_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("cascade_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children")

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    child_repo = _make_mock_repo(Child, is_async=is_async)

    existing_parent = await _add_item(parent_repo, Parent(id=1, name="p1"), is_async=is_async)
    new_child = await _add_item(
        child_repo,
        Child(id=10, name="c1", parent=existing_parent),
        is_async=is_async,
    )
    assert new_child.parent is existing_parent
    assert new_child.parent_id == 1

    existing_child = await _add_item(child_repo, Child(id=20, name="c2"), is_async=is_async)
    new_parent = await _add_item(
        parent_repo,
        Parent(id=2, name="p2", children=[existing_child]),
        is_async=is_async,
    )
    assert existing_child.parent is new_parent
    assert existing_child.parent_id == 2

    updated_parent = await _call_repo(
        parent_repo,
        "upsert",
        Parent(id=1, name="p1-updated"),
        is_async=is_async,
    )
    assert updated_parent.name == "p1-updated"

    found, created = await _call_repo(
        parent_repo,
        "get_or_upsert",
        match_fields=["name"],
        id=1,
        name="p1-updated",
        is_async=is_async,
    )
    assert created is False
    assert found.id == 1


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_fk_default_and_self_referential_fk_resolve_after_add(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Node(Base):
        __tablename__ = "self_nodes"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("self_nodes.id"), default=1, nullable=True)
        parent: Mapped[Optional[Node]] = relationship(remote_side="Node.id")

    repo = _make_mock_repo(Node, is_async=is_async)
    root = await _add_item(repo, Node(id=1, parent_id=1), is_async=is_async)
    assert root.parent is root

    child_with_default_fk = await _add_item(repo, Node(id=2), is_async=is_async)
    assert child_with_default_fk.parent_id == 1
    assert child_with_default_fk.parent is root


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_same_instance_readd_and_shared_cascade_add_many(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Author(Base):
        __tablename__ = "shared_authors"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        books: Mapped[list[Book]] = relationship(back_populates="author")

    class Book(Base):
        __tablename__ = "shared_books"

        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str]
        author_id: Mapped[Optional[int]] = mapped_column(ForeignKey("shared_authors.id"), nullable=True)
        author: Mapped[Optional[Author]] = relationship(back_populates="books")

    author_repo = _make_mock_repo(Author, is_async=is_async)
    book_repo = _make_mock_repo(Book, is_async=is_async)

    author = Author(id=1, name="Ada")
    book_1 = Book(id=10, title="First", author=author)
    book_2 = Book(id=20, title="Second", author=author)

    # Adding book_1 cascades author and book_2; add_many must accept the same book_2 instance.
    await _call_repo(book_repo, "add_many", [book_1, book_2], is_async=is_async)
    assert await _call_repo(author_repo, "count", is_async=is_async) == 1
    assert await _call_repo(book_repo, "count", is_async=is_async) == 2

    # Re-adding the exact same stored instance is a no-op, and still cascades newly attached children.
    book_3 = Book(id=30, title="Third", author=author)
    await _add_item(author_repo, author, is_async=is_async)
    assert await _call_repo(book_repo, "count", is_async=is_async) == 3
    assert book_3.author_id == 1

    # Adding a distinct instance with an existing PK still raises DuplicateKeyError.
    with pytest.raises(DuplicateKeyError):
        await _add_item(book_repo, Book(id=20, title="Conflict"), is_async=is_async)


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_cascaded_distinct_duplicate_raises_and_rolls_back(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "cascade_dup_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "cascade_dup_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("cascade_dup_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children")

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    child_repo = _make_mock_repo(Child, is_async=is_async)

    original_parent = await _add_item(parent_repo, Parent(id=1, name="orig-parent"), is_async=is_async)
    original_child = await _add_item(child_repo, Child(id=10, name="orig-child", parent_id=1), is_async=is_async)
    assert original_parent.children == [original_child]

    # New Parent cascading a distinct Child whose PK collides with an existing Child must fail and roll back Parent.
    with pytest.raises(DuplicateKeyError):
        await _add_item(
            parent_repo,
            Parent(id=2, name="new-parent", children=[Child(id=10, name="conflict-child")]),
            is_async=is_async,
        )
    assert await _call_repo(parent_repo, "count", is_async=is_async) == 1
    assert await _call_repo(parent_repo, "get_or_none", 2, is_async=is_async) is None
    assert (await _call_repo(child_repo, "get", 10, is_async=is_async)).name == "orig-child"

    # New Child cascading a distinct Parent whose PK collides with an existing Parent must fail and roll back Child.
    with pytest.raises(DuplicateKeyError):
        await _add_item(
            child_repo,
            Child(id=20, name="new-child", parent=Parent(id=1, name="conflict-parent")),
            is_async=is_async,
        )
    assert await _call_repo(child_repo, "count", is_async=is_async) == 1
    assert await _call_repo(child_repo, "get_or_none", 20, is_async=is_async) is None
    assert (await _call_repo(parent_repo, "get", 1, is_async=is_async)).name == "orig-parent"
    assert original_parent.children == [original_child]


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_failed_cascade_does_not_pollute_parent_back_populates(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "two_pass_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "two_pass_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("two_pass_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children")
        notes: Mapped[list[Note]] = relationship(back_populates="child")

    class Note(Base):
        __tablename__ = "two_pass_notes"

        id: Mapped[int] = mapped_column(primary_key=True)
        child_id: Mapped[Optional[int]] = mapped_column(ForeignKey("two_pass_children.id"), nullable=True)
        child: Mapped[Optional[Child]] = relationship(back_populates="notes")

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    child_repo = _make_mock_repo(Child, is_async=is_async)
    note_repo = _make_mock_repo(Note, is_async=is_async)

    existing_parent = await _add_item(parent_repo, Parent(id=1), is_async=is_async)
    await _add_item(note_repo, Note(id=100), is_async=is_async)

    # Child has parent_id=1 and cascades a conflicting Note(id=100): rollback must leave existing_parent.children clean.
    with pytest.raises(DuplicateKeyError):
        await _add_item(
            child_repo,
            Child(id=10, parent_id=1, notes=[Note(id=100)]),
            is_async=is_async,
        )
    assert await _call_repo(child_repo, "count", is_async=is_async) == 0
    assert existing_parent.children == []


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_rejected_duplicate_does_not_mutate_related_stored_objects(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Owner(Base):
        __tablename__ = "no_mutate_owners"

        id: Mapped[int] = mapped_column(primary_key=True)
        items: Mapped[list[OwnedItem]] = relationship()
        profile: Mapped[Optional[OwnerProfile]] = relationship(uselist=False)

    class OwnedItem(Base):
        __tablename__ = "no_mutate_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("no_mutate_owners.id"), nullable=True)

    class OwnerProfile(Base):
        __tablename__ = "no_mutate_profiles"

        id: Mapped[int] = mapped_column(primary_key=True)
        owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("no_mutate_owners.id"), nullable=True)
        owner: Mapped[Optional[Owner]] = relationship(uselist=False, overlaps="profile")

    owner_repo = _make_mock_repo(Owner, is_async=is_async)
    item_repo = _make_mock_repo(OwnedItem, is_async=is_async)
    profile_repo = _make_mock_repo(OwnerProfile, is_async=is_async)

    owner_1 = await _add_item(owner_repo, Owner(id=1), is_async=is_async)
    owner_2 = await _add_item(owner_repo, Owner(id=2), is_async=is_async)
    existing_item = await _add_item(item_repo, OwnedItem(id=10, owner_id=2), is_async=is_async)
    existing_profile = await _add_item(profile_repo, OwnerProfile(id=50, owner=owner_1), is_async=is_async)
    assert owner_1.profile is existing_profile
    assert owner_2.profile is None

    # Duplicate Owner(id=1) carrying existing_item must not overwrite existing_item.owner_id.
    with pytest.raises(DuplicateKeyError):
        await _add_item(owner_repo, Owner(id=1, items=[existing_item]), is_async=is_async)
    assert existing_item.owner_id == 2

    # Duplicate OwnerProfile(id=50) pointing to owner_2 must not mutate owner_2.profile.
    with pytest.raises(DuplicateKeyError):
        await _add_item(profile_repo, OwnerProfile(id=50, owner=owner_2), is_async=is_async)
    assert owner_2.profile is None


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_duplicate_detection_with_custom_equality(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class CustomEqItem(Base):
        __tablename__ = "custom_eq_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]

        def __eq__(self, other: object) -> bool:
            return isinstance(other, CustomEqItem) and self.name == other.name

        def __hash__(self) -> int:
            return hash(self.name)

    repo = _make_mock_repo(CustomEqItem, is_async=is_async)
    item = await _add_item(repo, CustomEqItem(id=1, name="same"), is_async=is_async)

    # Distinct instance with same PK and equal value must still raise DuplicateKeyError.
    with pytest.raises(DuplicateKeyError):
        await _add_item(repo, CustomEqItem(id=1, name="same"), is_async=is_async)

    # Same Python instance re-added is a no-op; distinct PK with equal value succeeds.
    await _add_item(repo, item, is_async=is_async)
    second = await _add_item(repo, CustomEqItem(id=2, name="same"), is_async=is_async)
    assert second.id == 2
    assert await _call_repo(repo, "count", is_async=is_async) == 2


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_add_matches_sql_for_new_and_related_rows(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Owner(Base):
        __tablename__ = "sql_match_owners"

        id: Mapped[int] = mapped_column(primary_key=True)
        items: Mapped[list[Item]] = relationship()
        profile: Mapped[Optional[Profile]] = relationship(uselist=False)

    class Item(Base):
        __tablename__ = "sql_match_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sql_match_owners.id"))

    class Profile(Base):
        __tablename__ = "sql_match_profiles"

        id: Mapped[int] = mapped_column(primary_key=True)
        owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sql_match_owners.id"))

    owners = _make_mock_repo(Owner, is_async=is_async)
    items = _make_mock_repo(Item, is_async=is_async)
    profiles = _make_mock_repo(Profile, is_async=is_async)

    first = await _add_item(owners, Owner(items=[Item(), Item()]), is_async=is_async)
    second = await _add_item(owners, Owner(), is_async=is_async)
    assert [first.id, second.id] == [1, 2]
    assert sorted(item.id for item in first.items) == [1, 2]
    assert all(item.owner_id == 1 for item in first.items)

    profile = await _add_item(profiles, Profile(id=7, owner_id=1), is_async=is_async)
    third = await _add_item(owners, Owner(id=3, profile=profile), is_async=is_async)
    assert third.id == 3
    assert profile.owner_id == 3

    zero_profile = await _add_item(profiles, Profile(id=8, owner_id=1), is_async=is_async)
    zero_owner = await _add_item(owners, Owner(id=0, profile=zero_profile), is_async=is_async)
    assert zero_owner.id == 0
    assert zero_profile.owner_id == 0

    item = await _add_item(items, Item(id=10, owner_id=2), is_async=is_async)
    await _add_item(items, Item(id=20), is_async=is_async)
    with pytest.raises(DuplicateKeyError):
        await _add_item(owners, Owner(id=4, profile=profile, items=[item, Item(id=20)]), is_async=is_async)
    assert item.owner_id == 2
    assert profile.owner_id == 3
    assert await _call_repo(owners, "get_or_none", 4, is_async=is_async) is None

    # Duplicate keys within a single add() cascade must also be rejected cleanly.
    with pytest.raises(DuplicateKeyError):
        await _add_item(owners, Owner(id=5, items=[Item(id=30), Item(id=30)]), is_async=is_async)
    assert await _call_repo(owners, "get_or_none", 5, is_async=is_async) is None
    assert await _call_repo(items, "get_or_none", 30, is_async=is_async) is None


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_generated_ids_are_shared_across_inheritance(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Employee(Base):
        __tablename__ = "shared_id_employees"

        id: Mapped[int] = mapped_column(primary_key=True)
        type: Mapped[str]
        __mapper_args__ = {"polymorphic_identity": "employee", "polymorphic_on": "type"}

    class Manager(Employee):
        __tablename__ = "shared_id_managers"

        id: Mapped[int] = mapped_column(ForeignKey("shared_id_employees.id"), primary_key=True)
        __mapper_args__ = {"polymorphic_identity": "manager"}

    employees = _make_mock_repo(Employee, is_async=is_async)
    managers = _make_mock_repo(Manager, is_async=is_async)

    employee = await _add_item(employees, Employee(), is_async=is_async)
    manager = await _add_item(managers, Manager(), is_async=is_async)
    next_employee = await _add_item(employees, Employee(), is_async=is_async)

    assert [employee.id, manager.id, next_employee.id] == [1, 2, 3]


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_callable_default_runs_once_per_add(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    calls = 0

    def _none_default() -> Optional[str]:
        nonlocal calls
        calls += 1
        return None

    class DefaultCountItem(Base):
        __tablename__ = "default_count_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        note: Mapped[Optional[str]] = mapped_column(default=_none_default, nullable=True)

    repo = _make_mock_repo(DefaultCountItem, is_async=is_async)
    created = await _add_item(repo, DefaultCountItem(), is_async=is_async)
    assert created.id == 1
    assert created.note is None
    assert calls == 1


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_prepare_new_edge_cases(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    # 1. Explicit Python default takes precedence over autoincrement=True PK.
    class ExplicitDefaultPk(Base):
        __tablename__ = "explicit_default_pk"

        id: Mapped[int] = mapped_column(primary_key=True, default=lambda: 99, autoincrement=True)

    # 2. Multi-hop unidirectional FK-as-PK chain propagates keys to a fixed point.
    class ChainUser(Base):
        __tablename__ = "chain_users"

        id: Mapped[int] = mapped_column(primary_key=True)

    class ChainProfile(Base):
        __tablename__ = "chain_profiles"

        user_id: Mapped[int] = mapped_column(ForeignKey("chain_users.id"), primary_key=True)
        user: Mapped[ChainUser] = relationship()

    class ChainSettings(Base):
        __tablename__ = "chain_settings"

        profile_id: Mapped[int] = mapped_column(ForeignKey("chain_profiles.user_id"), primary_key=True)
        profile: Mapped[ChainProfile] = relationship()

    # 3. Concrete table inheritance uses independent ID spaces per concrete table.
    class AbstractItem(AbstractConcreteBase, Base):
        strict_attrs = True

    class ConcreteAlpha(AbstractItem):
        __tablename__ = "concrete_alpha"
        __mapper_args__ = {"polymorphic_identity": "alpha", "concrete": True}

        id: Mapped[int] = mapped_column(primary_key=True)

    class ConcreteParent(ConcreteBase, Base):
        __tablename__ = "concrete_parent"

        id: Mapped[int] = mapped_column(primary_key=True)

    class ConcreteChild(ConcreteParent):
        __tablename__ = "concrete_child"
        __mapper_args__ = {"polymorphic_identity": "child", "concrete": True}

        id: Mapped[int] = mapped_column(primary_key=True)

    # 4. WriteOnlyMapped and excluded FK columns do not crash add().
    class WriteOnlyOwner(Base):
        __tablename__ = "write_only_owners"

        id: Mapped[int] = mapped_column(primary_key=True)
        items: WriteOnlyMapped[WriteOnlyItem] = relationship()

    class WriteOnlyItem(Base):
        __tablename__ = "write_only_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("write_only_owners.id"), nullable=True)

    class ExcludedChildOwner(Base):
        __tablename__ = "excluded_child_owners"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[ExcludedChild]] = relationship()

    excluded_child_table = Table(
        "excluded_children",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("owner_id", Integer, ForeignKey("excluded_child_owners.id"), nullable=True),
    )

    class ExcludedChild(Base):
        __table__ = excluded_child_table
        __mapper_args__ = {"exclude_properties": ["owner_id"]}

    explicit_repo = _make_mock_repo(ExplicitDefaultPk, is_async=is_async)
    explicit_row = await _add_item(explicit_repo, ExplicitDefaultPk(), is_async=is_async)
    assert explicit_row.id == 99

    settings_repo = _make_mock_repo(ChainSettings, is_async=is_async)
    first_settings = await _add_item(
        settings_repo,
        ChainSettings(profile=ChainProfile(user=ChainUser())),
        is_async=is_async,
    )
    second_settings = await _add_item(
        settings_repo,
        ChainSettings(profile=ChainProfile(user=ChainUser())),
        is_async=is_async,
    )
    assert first_settings.profile_id == 1
    assert second_settings.profile_id == 2
    assert (await _call_repo(settings_repo, "get", 1, is_async=is_async)) is first_settings
    assert (await _call_repo(settings_repo, "get", 2, is_async=is_async)) is second_settings

    alpha_repo = _make_mock_repo(ConcreteAlpha, is_async=is_async)
    a1 = await _add_item(alpha_repo, ConcreteAlpha(), is_async=is_async)
    a2 = await _add_item(alpha_repo, ConcreteAlpha(), is_async=is_async)
    assert [a1.id, a2.id] == [1, 2]

    c_parent_repo = _make_mock_repo(ConcreteParent, is_async=is_async)
    c_child_repo = _make_mock_repo(ConcreteChild, is_async=is_async)
    cp1 = await _add_item(c_parent_repo, ConcreteParent(), is_async=is_async)
    cc1 = await _add_item(c_child_repo, ConcreteChild(), is_async=is_async)
    assert [cp1.id, cc1.id] == [1, 1]

    wo_repo = _make_mock_repo(WriteOnlyOwner, is_async=is_async)
    wo = await _add_item(wo_repo, WriteOnlyOwner(), is_async=is_async)
    assert wo.id == 1

    ex_owner_repo = _make_mock_repo(ExcludedChildOwner, is_async=is_async)
    ex_owner = await _add_item(ex_owner_repo, ExcludedChildOwner(children=[ExcludedChild()]), is_async=is_async)
    assert ex_owner.id == 1
    assert ex_owner.children[0].id == 1


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_add_m2m_does_not_leak_association_column(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    item_tags = Table(
        "m2m_no_leak_item_tags",
        Base.metadata,
        Column("item_id", ForeignKey("m2m_no_leak_items.id"), primary_key=True),
        Column("tag_id", ForeignKey("m2m_no_leak_tags.id"), primary_key=True),
    )

    class Item(Base):
        __tablename__ = "m2m_no_leak_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        tags: Mapped[list[Tag]] = relationship(secondary=item_tags, back_populates="items")

    class Tag(Base):
        __tablename__ = "m2m_no_leak_tags"

        id: Mapped[int] = mapped_column(primary_key=True)
        items: Mapped[list[Item]] = relationship(secondary=item_tags, back_populates="tags")

    item_repo = _make_mock_repo(Item, is_async=is_async)
    tag = Tag(id=1)
    item = await _add_item(item_repo, Item(id=10, tags=[tag]), is_async=is_async)

    assert item.tags == [tag]
    assert tag.items == [item]
    assert "tag_id" not in tag.__dict__
    assert "item_id" not in item.__dict__

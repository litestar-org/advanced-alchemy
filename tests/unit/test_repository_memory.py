"""Unit tests for in-memory mock repositories."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any, Optional, cast
from unittest.mock import AsyncMock, MagicMock, create_autospec
from uuid import UUID, uuid4

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    ColumnElement,
    Dialect,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    Select,
    String,
    Table,
    and_,
    create_engine,
    insert,
    literal,
    select,
)
from sqlalchemy.ext.associationproxy import AssociationProxy, association_proxy
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.ext.declarative import AbstractConcreteBase, ConcreteBase
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    MappedAsDataclass,
    Session,
    WriteOnlyMapped,
    foreign,
    mapped_column,
    relationship,
)

from advanced_alchemy.exceptions import DuplicateKeyError, IntegrityError, MultipleResultsFoundError
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository
from advanced_alchemy.repository._util import DEFAULT_ERROR_MESSAGE_TEMPLATES
from advanced_alchemy.repository.memory import (
    SQLAlchemyAsyncMockRepository,
    SQLAlchemySyncMockRepository,
)
from advanced_alchemy.repository.memory.base import InMemoryFilterEvaluator, InMemoryStore, MockDialect
from advanced_alchemy.service import SQLAlchemyAsyncRepositoryService, SQLAlchemySyncRepositoryService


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


def _make_mock_service(model_type: type[Any], *, is_async: bool) -> Any:
    if is_async:
        async_repo_cls: Any = type("AsyncMockModelRepo", (SQLAlchemyAsyncMockRepository,), {"model_type": model_type})

        class AsyncService(SQLAlchemyAsyncRepositoryService[Any, Any]):
            repository_type = async_repo_cls

        return AsyncService(session=_make_async_session())

    sync_repo_cls: Any = type("SyncMockModelRepo", (SQLAlchemySyncMockRepository,), {"model_type": model_type})

    class SyncService(SQLAlchemySyncRepositoryService[Any, Any]):
        repository_type = sync_repo_cls

    return SyncService(session=_make_sync_session())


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


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_schema_table_args_string_and_column_fks(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class SchemaBase(DeclarativeBase):
        pass

    class Parent(SchemaBase):
        __tablename__ = "parents"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        string_children: Mapped[list[StringChild]] = relationship(back_populates="parent")
        column_children: Mapped[list[ColumnChild]] = relationship(back_populates="parent")

    class StringChild(SchemaBase):
        __tablename__ = "string_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("app.parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="string_children")

    class ColumnChild(SchemaBase):
        __tablename__ = "column_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey(Parent.id))
        parent: Mapped[Parent] = relationship(back_populates="column_children")

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    string_child_repo = _make_mock_repo(StringChild, is_async=is_async)
    column_child_repo = _make_mock_repo(ColumnChild, is_async=is_async)

    parent = await _add_item(parent_repo, Parent(id=1), is_async=is_async)
    string_child = await _add_item(string_child_repo, StringChild(id=10, parent_id=1), is_async=is_async)
    column_child = await _add_item(column_child_repo, ColumnChild(id=20, parent_id=1), is_async=is_async)
    orphan_child = await _add_item(string_child_repo, StringChild(id=30, parent_id=999), is_async=is_async)
    nullable_child = await _add_item(string_child_repo, StringChild(id=40, parent_id=None), is_async=is_async)
    unset_fk_child = await _add_item(string_child_repo, StringChild(id=45), is_async=is_async)

    assert string_child.parent is parent
    assert column_child.parent is parent
    assert string_child in parent.string_children
    assert column_child in parent.column_children
    assert orphan_child.parent is None
    assert nullable_child.parent is None
    assert unset_fk_child.parent is None

    attached_parent = await _add_item(
        parent_repo,
        Parent(id=2, string_children=[StringChild(id=50)]),
        is_async=is_async,
    )
    assert attached_parent.string_children[0].parent_id == 2
    assert attached_parent.string_children[0].parent is attached_parent


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_metadata_schema_all_fk_styles(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class MetaSchemaBase(DeclarativeBase):
        metadata = MetaData(schema="app")

    class Parent(MetaSchemaBase):
        __tablename__ = "parents"
        id: Mapped[int] = mapped_column(primary_key=True)

    class UnqualifiedStringChild(MetaSchemaBase):
        __tablename__ = "unqualified_children"
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("parents.id"))
        parent: Mapped[Parent] = relationship()

    class QualifiedStringChild(MetaSchemaBase):
        __tablename__ = "qualified_children"
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("app.parents.id"))
        parent: Mapped[Parent] = relationship()

    class ColumnChild(MetaSchemaBase):
        __tablename__ = "column_children"
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey(Parent.id))
        parent: Mapped[Parent] = relationship()

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    parent = await _add_item(parent_repo, Parent(id=1), is_async=is_async)

    for child_cls in (UnqualifiedStringChild, QualifiedStringChild, ColumnChild):
        child_repo = _make_mock_repo(child_cls, is_async=is_async)
        child = await _add_item(child_repo, child_cls(id=10, parent_id=1), is_async=is_async)
        assert child.parent is parent


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_cross_schema_same_tablename_no_collision(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class MultiSchemaBase(DeclarativeBase):
        pass

    class ItemA(MultiSchemaBase):
        __tablename__ = "items"
        __table_args__ = {"schema": "schema_a"}
        id: Mapped[int] = mapped_column(primary_key=True)

    class ItemB(MultiSchemaBase):
        __tablename__ = "items"
        __table_args__ = {"schema": "schema_b"}
        id: Mapped[int] = mapped_column(primary_key=True)

    class RefA(MultiSchemaBase):
        __tablename__ = "refs_a"
        __table_args__ = {"schema": "schema_a"}
        id: Mapped[int] = mapped_column(primary_key=True)
        item_id: Mapped[int] = mapped_column(ForeignKey("schema_a.items.id"))
        item: Mapped[ItemA] = relationship()

    class RefB(MultiSchemaBase):
        __tablename__ = "refs_b"
        __table_args__ = {"schema": "schema_b"}
        id: Mapped[int] = mapped_column(primary_key=True)
        item_id: Mapped[int] = mapped_column(ForeignKey("schema_b.items.id"))
        item: Mapped[ItemB] = relationship()

    item_a = await _add_item(_make_mock_repo(ItemA, is_async=is_async), ItemA(id=1), is_async=is_async)
    item_b = await _add_item(_make_mock_repo(ItemB, is_async=is_async), ItemB(id=1), is_async=is_async)
    ref_a = await _add_item(_make_mock_repo(RefA, is_async=is_async), RefA(id=10, item_id=1), is_async=is_async)
    ref_b = await _add_item(_make_mock_repo(RefB, is_async=is_async), RefB(id=20, item_id=1), is_async=is_async)

    assert ref_a.item is item_a
    assert ref_b.item is item_b


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_schema_association_object_m2m_and_self_ref(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class ComplexSchemaBase(DeclarativeBase):
        pass

    item_tag_table = Table(
        "item_tags",
        ComplexSchemaBase.metadata,
        Column("item_id", ForeignKey("app.items.id"), primary_key=True),
        Column("tag_id", ForeignKey("app.tags.id"), primary_key=True),
        schema="app",
    )

    class User(ComplexSchemaBase):
        __tablename__ = "users"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        memberships: Mapped[list[Membership]] = relationship(back_populates="user")
        groups: AssociationProxy[list[Group]] = association_proxy("memberships", "group")

    class Group(ComplexSchemaBase):
        __tablename__ = "groups"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        memberships: Mapped[list[Membership]] = relationship(back_populates="group")

    class Membership(ComplexSchemaBase):
        __tablename__ = "memberships"
        __table_args__ = {"schema": "app"}
        user_id: Mapped[int] = mapped_column(ForeignKey("app.users.id"), primary_key=True)
        group_id: Mapped[int] = mapped_column(ForeignKey("app.groups.id"), primary_key=True)
        user: Mapped[User] = relationship(back_populates="memberships")
        group: Mapped[Group] = relationship(back_populates="memberships")

    class Item(ComplexSchemaBase):
        __tablename__ = "items"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        tags: Mapped[list[Tag]] = relationship(secondary=item_tag_table, back_populates="items")

    class Tag(ComplexSchemaBase):
        __tablename__ = "tags"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        items: Mapped[list[Item]] = relationship(secondary=item_tag_table, back_populates="tags")

    class Node(ComplexSchemaBase):
        __tablename__ = "nodes"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("app.nodes.id"), nullable=True)
        parent: Mapped[Optional[Node]] = relationship(remote_side="Node.id", back_populates="children")
        children: Mapped[list[Node]] = relationship(back_populates="parent")

    user = await _add_item(_make_mock_repo(User, is_async=is_async), User(id=1), is_async=is_async)
    group = await _add_item(_make_mock_repo(Group, is_async=is_async), Group(id=2), is_async=is_async)
    membership = await _add_item(
        _make_mock_repo(Membership, is_async=is_async),
        Membership(user_id=1, group_id=2),
        is_async=is_async,
    )
    assert membership.user is user
    assert membership.group is group
    assert list(user.groups) == [group]

    tag = Tag(id=1)
    item = await _add_item(_make_mock_repo(Item, is_async=is_async), Item(id=10, tags=[tag]), is_async=is_async)
    assert item.tags == [tag]
    assert tag.items == [item]

    node_repo = _make_mock_repo(Node, is_async=is_async)
    root = await _add_item(node_repo, Node(id=1, parent_id=None), is_async=is_async)
    child = await _add_item(node_repo, Node(id=2, parent_id=1), is_async=is_async)
    assert child.parent is root
    assert root.children == [child]


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_schema_joined_table_inheritance(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class InheritanceBase(DeclarativeBase):
        pass

    class Org(InheritanceBase):
        __tablename__ = "orgs"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)

    class Employee(InheritanceBase):
        __tablename__ = "employees"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        org_id: Mapped[int] = mapped_column(ForeignKey("app.orgs.id"))
        org: Mapped[Org] = relationship()
        type: Mapped[str]
        __mapper_args__ = {"polymorphic_identity": "employee", "polymorphic_on": "type"}

    class Manager(Employee):
        __tablename__ = "managers"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(ForeignKey("app.employees.id"), primary_key=True)
        department: Mapped[str]
        tasks: Mapped[list[Task]] = relationship(back_populates="manager")
        __mapper_args__ = {"polymorphic_identity": "manager"}

    class Badge(InheritanceBase):
        __tablename__ = "badges"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        employee_id: Mapped[int] = mapped_column(ForeignKey("app.employees.id"))
        employee: Mapped[Employee] = relationship()

    class Task(InheritanceBase):
        __tablename__ = "tasks"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        manager_id: Mapped[int] = mapped_column(ForeignKey("app.managers.id"))
        manager: Mapped[Manager] = relationship(back_populates="tasks")

    org = await _add_item(_make_mock_repo(Org, is_async=is_async), Org(id=100), is_async=is_async)
    employee = await _add_item(
        _make_mock_repo(Employee, is_async=is_async),
        Employee(id=1, org_id=100),
        is_async=is_async,
    )
    manager = await _add_item(
        _make_mock_repo(Manager, is_async=is_async),
        Manager(id=2, org_id=100, department="eng"),
        is_async=is_async,
    )
    badge = await _add_item(
        _make_mock_repo(Badge, is_async=is_async),
        Badge(id=10, employee_id=1),
        is_async=is_async,
    )
    manager_badge = await _add_item(
        _make_mock_repo(Badge, is_async=is_async),
        Badge(id=11, employee_id=2),
        is_async=is_async,
    )
    task = await _add_item(
        _make_mock_repo(Task, is_async=is_async),
        Task(id=20, manager_id=2),
        is_async=is_async,
    )

    assert employee.org is org
    assert manager.org is org
    assert badge.employee is employee
    assert manager_badge.employee is manager
    assert task.manager is manager


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_unmapped_core_table_and_undeclared_fk(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class CoreFkBase(DeclarativeBase):
        pass

    Table("external_refs", CoreFkBase.metadata, Column("id", Integer, primary_key=True))

    class LocalItem(CoreFkBase):
        __tablename__ = "local_items"
        id: Mapped[int] = mapped_column(primary_key=True)
        ext_id: Mapped[int] = mapped_column(ForeignKey("external_refs.id"))
        undeclared_id: Mapped[int] = mapped_column(ForeignKey("external_schema.ghost_refs.id"))

    repo = _make_mock_repo(LocalItem, is_async=is_async)
    item = await _add_item(repo, LocalItem(id=1, ext_id=99, undeclared_id=88), is_async=is_async)

    assert item.ext_id == 99
    assert item.undeclared_id == 88


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_shared_pk_o2m_renamed_fk_and_non_pk_target(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class EdgeBase(DeclarativeBase):
        pass

    class User(EdgeBase):
        __tablename__ = "users"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        profile: Mapped[Optional[Profile]] = relationship(back_populates="user", uselist=False)

    class Profile(EdgeBase):
        __tablename__ = "profiles"
        __table_args__ = (ForeignKeyConstraint(["fk_uid"], ["app.users.id"]), {"schema": "app"})
        user_id: Mapped[int] = mapped_column("fk_uid", primary_key=True)
        user: Mapped[User] = relationship(back_populates="profile")
        user_readonly: Mapped[User] = relationship(viewonly=True)
        notes: Mapped[list[Note]] = relationship(back_populates="profile")

    class Note(EdgeBase):
        __tablename__ = "notes"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        profile_id: Mapped[int] = mapped_column(ForeignKey("app.profiles.fk_uid"))
        profile: Mapped[Profile] = relationship(back_populates="notes")

    class CodeItem(EdgeBase):
        __tablename__ = "code_items"
        __table_args__ = {"schema": "app"}
        id: Mapped[str] = mapped_column(String, primary_key=True)
        code: Mapped[str] = mapped_column(String, unique=True)

    class CodeRef(EdgeBase):
        __tablename__ = "code_refs"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        item_code: Mapped[str] = mapped_column(String, ForeignKey("app.code_items.code"))
        item: Mapped[Optional[CodeItem]] = relationship()

    class CompositeParent(EdgeBase):
        __tablename__ = "composite_parents"
        __table_args__ = {"schema": "app"}
        tenant_id: Mapped[int] = mapped_column(primary_key=True)
        id: Mapped[int] = mapped_column(primary_key=True)

    class CompositeChild(EdgeBase):
        __tablename__ = "composite_children"
        __table_args__ = (
            ForeignKeyConstraint(
                ["tenant_id", "parent_id"],
                ["app.composite_parents.tenant_id", "app.composite_parents.id"],
            ),
            {"schema": "app"},
        )
        id: Mapped[int] = mapped_column(primary_key=True)
        tenant_id: Mapped[int]
        parent_id: Mapped[int]
        parent: Mapped[Optional[CompositeParent]] = relationship()

    user = await _add_item(_make_mock_repo(User, is_async=is_async), User(id=1), is_async=is_async)
    profile = await _add_item(_make_mock_repo(Profile, is_async=is_async), Profile(user_id=1), is_async=is_async)
    note = await _add_item(_make_mock_repo(Note, is_async=is_async), Note(id=10, profile_id=1), is_async=is_async)
    assert profile.user is user
    assert user.profile is profile
    assert profile.user_readonly is user
    assert note.profile is profile
    assert note in profile.notes

    await _add_item(_make_mock_repo(CodeItem, is_async=is_async), CodeItem(id="abc", code="xyz"), is_async=is_async)
    code_ref = await _add_item(
        _make_mock_repo(CodeRef, is_async=is_async),
        CodeRef(id=1, item_code="abc"),
        is_async=is_async,
    )
    assert code_ref.item is None

    composite_parent = await _add_item(
        _make_mock_repo(CompositeParent, is_async=is_async),
        CompositeParent(tenant_id=1, id=2),
        is_async=is_async,
    )
    composite_child = await _add_item(
        _make_mock_repo(CompositeChild, is_async=is_async),
        CompositeChild(id=10, tenant_id=1, parent_id=2),
        is_async=is_async,
    )
    assert composite_child.tenant_id == 1
    assert composite_child.parent_id == 2
    assert composite_child.parent is composite_parent


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_excluded_fk_composite_join_falsy_and_prepopulated(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class GuardBase(DeclarativeBase):
        pass

    class Parent(GuardBase):
        __tablename__ = "parents"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        tenant_id: Mapped[int] = mapped_column(default=100)

    excluded_fk_table = Table(
        "excluded_fk_children",
        GuardBase.metadata,
        Column("id", Integer, primary_key=True),
        Column("parent_id", Integer, ForeignKey("app.parents.id"), nullable=True),
        schema="app",
    )

    class ExcludedFkChild(GuardBase):
        __table__ = excluded_fk_table
        parent: Mapped[Optional[Parent]] = relationship()
        __mapper_args__ = {"exclude_properties": ["parent_id"]}

    class MixedJoinChild(GuardBase):
        __tablename__ = "mixed_join_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("app.parents.id"))
        tenant_id: Mapped[int]
        parent: Mapped[Optional[Parent]] = relationship(
            primaryjoin=lambda: and_(
                MixedJoinChild.parent_id == Parent.id,
                MixedJoinChild.tenant_id == Parent.tenant_id,
            ),
            foreign_keys=lambda: [MixedJoinChild.parent_id],
        )

    class PrepopulatedChild(GuardBase):
        __tablename__ = "prepopulated_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("app.parents.id"))
        parent: Mapped[Optional[Parent]] = relationship()

    class ZeroKeyParent(GuardBase):
        __tablename__ = "zero_key_parents"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)

    class ZeroKeyChild(GuardBase):
        __tablename__ = "zero_key_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("app.zero_key_parents.id"))
        parent: Mapped[Optional[ZeroKeyParent]] = relationship()

    class StrKeyParent(GuardBase):
        __tablename__ = "str_key_parents"
        __table_args__ = {"schema": "app"}
        id: Mapped[str] = mapped_column(String, primary_key=True)

    class StrKeyChild(GuardBase):
        __tablename__ = "str_key_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[str] = mapped_column(String, ForeignKey("app.str_key_parents.id"))
        parent: Mapped[Optional[StrKeyParent]] = relationship()

    class UuidKeyParent(GuardBase):
        __tablename__ = "uuid_key_parents"
        __table_args__ = {"schema": "app"}
        id: Mapped[UUID] = mapped_column(primary_key=True)

    class UuidKeyChild(GuardBase):
        __tablename__ = "uuid_key_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[UUID] = mapped_column(ForeignKey("app.uuid_key_parents.id"))
        parent: Mapped[Optional[UuidKeyParent]] = relationship()

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    parent_1 = await _add_item(parent_repo, Parent(id=1, tenant_id=100), is_async=is_async)
    parent_2 = Parent(id=2, tenant_id=200)

    excluded_child = await _add_item(
        _make_mock_repo(ExcludedFkChild, is_async=is_async),
        ExcludedFkChild(id=1),
        is_async=is_async,
    )
    assert excluded_child.parent is None

    mixed_child = await _add_item(
        _make_mock_repo(MixedJoinChild, is_async=is_async),
        MixedJoinChild(id=1, parent_id=1, tenant_id=200),
        is_async=is_async,
    )
    assert mixed_child.parent is None

    prepopulated_child = await _add_item(
        _make_mock_repo(PrepopulatedChild, is_async=is_async),
        PrepopulatedChild(id=1, parent_id=1, parent=parent_2),
        is_async=is_async,
    )
    assert prepopulated_child.parent is parent_2
    assert prepopulated_child.parent is not parent_1

    zero_parent = await _add_item(
        _make_mock_repo(ZeroKeyParent, is_async=is_async),
        ZeroKeyParent(id=0),
        is_async=is_async,
    )
    zero_child = await _add_item(
        _make_mock_repo(ZeroKeyChild, is_async=is_async),
        ZeroKeyChild(id=1, parent_id=0),
        is_async=is_async,
    )
    assert zero_child.parent is zero_parent

    empty_parent = await _add_item(
        _make_mock_repo(StrKeyParent, is_async=is_async),
        StrKeyParent(id=""),
        is_async=is_async,
    )
    empty_child = await _add_item(
        _make_mock_repo(StrKeyChild, is_async=is_async),
        StrKeyChild(id=1, parent_id=""),
        is_async=is_async,
    )
    assert empty_child.parent is empty_parent

    parent_uuid = uuid4()
    uuid_parent = await _add_item(
        _make_mock_repo(UuidKeyParent, is_async=is_async),
        UuidKeyParent(id=parent_uuid),
        is_async=is_async,
    )
    uuid_child = await _add_item(
        _make_mock_repo(UuidKeyChild, is_async=is_async),
        UuidKeyChild(id=1, parent_id=parent_uuid),
        is_async=is_async,
    )
    assert uuid_child.parent is uuid_parent


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_foreign_primaryjoin_without_db_fk(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class LogicalFkBase(DeclarativeBase):
        pass

    class Parent(LogicalFkBase):
        __tablename__ = "logical_parents"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)

    class Child(LogicalFkBase):
        __tablename__ = "logical_children"
        __table_args__ = {"schema": "app"}
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(
            primaryjoin=lambda: foreign(Child.parent_id) == Parent.id,
        )

    parent_repo = _make_mock_repo(Parent, is_async=is_async)
    child_repo = _make_mock_repo(Child, is_async=is_async)

    parent = await _add_item(parent_repo, Parent(id=1), is_async=is_async)
    child = await _add_item(child_repo, Child(id=10, parent_id=1), is_async=is_async)
    orphan = await _add_item(child_repo, Child(id=20, parent_id=999), is_async=is_async)

    assert child.parent is parent
    assert orphan.parent is None


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_update_foreign_key_across_operations(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "fk_update_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "fk_update_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(default="child")
        parent_id: Mapped[int] = mapped_column(ForeignKey("fk_update_parents.id"))
        parent: Mapped[Parent] = relationship(back_populates="children")

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)
    child_service = _make_mock_service(Child, is_async=is_async)

    parent_1 = Parent(id=1)
    parent_2 = Parent(id=2)
    parent_3 = Parent(id=3)
    await _call_repo(parents, "add_many", [parent_1, parent_2, parent_3], is_async=is_async)
    child_10 = await _call_repo(children, "add", Child(id=10, parent_id=1), is_async=is_async)
    child_20 = await _call_repo(children, "add", Child(id=20, parent_id=1), is_async=is_async)
    assert child_10.parent is parent_1
    assert parent_1.children == [child_10, child_20]

    # Verify update() switches foreign key and parent relationship
    updated = await _call_repo(children, "update", Child(id=10, parent_id=2), is_async=is_async)
    assert updated.parent_id == 2
    assert updated.parent is parent_2
    assert parent_1.children == [child_20]
    assert parent_2.children == [child_10]

    # Verify update_many() switches foreign keys across multiple records
    updated_many = await _call_repo(
        children,
        "update_many",
        [Child(id=10, parent_id=3), Child(id=20, parent_id=2)],
        is_async=is_async,
    )
    assert [(item.id, item.parent_id, item.parent) for item in updated_many] == [
        (10, 3, parent_3),
        (20, 2, parent_2),
    ]
    assert parent_1.children == []
    assert parent_2.children == [child_20]
    assert parent_3.children == [child_10]

    # Verify upsert() and upsert_many() relink updated foreign keys
    upserted = await _call_repo(children, "upsert", Child(id=10, parent_id=1), is_async=is_async)
    assert upserted.parent_id == 1
    assert upserted.parent is parent_1

    upserted_many = await _call_repo(
        children,
        "upsert_many",
        [Child(id=10, parent_id=2), Child(id=30, parent_id=3)],
        is_async=is_async,
    )
    assert upserted_many[0].parent_id == 2
    assert upserted_many[0].parent is parent_2
    assert upserted_many[1].parent_id == 3
    assert upserted_many[1].parent is parent_3

    # service.update() with dict payload and item_id
    svc_updated = await _call_repo(child_service, "update", {"parent_id": 1}, item_id=10, is_async=is_async)
    assert svc_updated.parent_id == 1
    assert svc_updated.parent is parent_1
    assert parent_1.children == [child_10]
    assert parent_2.children == [child_20]


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_update_foreign_key_in_place_and_get_and_update(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "inplace_fk_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "inplace_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("inplace_fk_parents.id"))
        parent: Mapped[Parent] = relationship(back_populates="children")

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)

    parent_1 = Parent(id=1)
    parent_2 = Parent(id=2)
    await _call_repo(parents, "add_many", [parent_1, parent_2], is_async=is_async)
    child = await _call_repo(children, "add", Child(id=10, parent_id=1), is_async=is_async)

    # In-place FK edit (obj is existing)
    child.parent_id = 2
    updated = await _call_repo(children, "update", child, is_async=is_async)
    assert updated is child
    assert updated.parent_id == 2
    assert updated.parent is parent_2
    assert parent_1.children == []
    assert parent_2.children == [child]

    # In-place relationship edit (obj is existing)
    child.parent = parent_1
    updated = await _call_repo(children, "update", child, is_async=is_async)
    assert updated.parent_id == 1
    assert updated.parent is parent_1
    assert parent_1.children == [child]
    assert parent_2.children == []

    # Verify get_and_update() handles in-place FK change
    found, was_updated = await _call_repo(
        children,
        "get_and_update",
        match_fields=["id"],
        id=10,
        parent_id=2,
        is_async=is_async,
    )
    assert was_updated is True
    assert found.parent_id == 2
    assert found.parent is parent_2

    # Verify get_or_upsert() handles in-place FK change
    found, created = await _call_repo(
        children,
        "get_or_upsert",
        match_fields=["id"],
        id=10,
        parent_id=1,
        is_async=is_async,
    )
    assert created is False
    assert found.parent_id == 1
    assert found.parent is parent_1

    # Parent-side collection update followed by child in-place FK update
    await _call_repo(parents, "update", Parent(id=2, children=[child]), is_async=is_async)
    assert child.parent_id == 2
    assert child.parent is parent_2

    child.parent_id = 1
    updated = await _call_repo(children, "update", child, is_async=is_async)
    assert updated.parent_id == 1
    assert updated.parent is parent_1


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_update_nullable_and_non_nullable_fk_and_relationship(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "nullable_fk_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        nullable_children: Mapped[list[NullableChild]] = relationship(back_populates="parent")
        default_children: Mapped[list[DefaultFkChild]] = relationship(back_populates="parent")
        required_children: Mapped[list[RequiredChild]] = relationship(back_populates="parent")

    class NullableChild(Base):
        __tablename__ = "nullable_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nullable_fk_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="nullable_children")

    class DefaultFkChild(Base):
        __tablename__ = "default_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(
            ForeignKey("nullable_fk_parents.id"),
            default=1,
            nullable=True,
        )
        parent: Mapped[Optional[Parent]] = relationship(back_populates="default_children")

    class RequiredChild(Base):
        __tablename__ = "required_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(default="orig")
        parent_id: Mapped[int] = mapped_column(ForeignKey("nullable_fk_parents.id"), nullable=False)
        parent: Mapped[Parent] = relationship(back_populates="required_children")

    class RequiredDefaultChild(Base):
        __tablename__ = "required_default_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("nullable_fk_parents.id"), default=1, nullable=False)
        parent: Mapped[Parent] = relationship()

    class SharedPkProfile(Base):
        __tablename__ = "shared_pk_profiles"

        parent_id: Mapped[int] = mapped_column(ForeignKey("nullable_fk_parents.id"), primary_key=True)
        bio: Mapped[str] = mapped_column(default="orig")
        parent: Mapped[Parent] = relationship()

    parents = _make_mock_repo(Parent, is_async=is_async)
    nullable_repo = _make_mock_repo(NullableChild, is_async=is_async)
    default_repo = _make_mock_repo(DefaultFkChild, is_async=is_async)
    default_service = _make_mock_service(DefaultFkChild, is_async=is_async)
    required_repo = _make_mock_repo(RequiredChild, is_async=is_async)
    required_default_repo = _make_mock_repo(RequiredDefaultChild, is_async=is_async)
    profile_repo = _make_mock_repo(SharedPkProfile, is_async=is_async)

    parent_1 = await _call_repo(parents, "add", Parent(id=1), is_async=is_async)

    # Clear nullable FK via transient instance
    child_1 = await _call_repo(nullable_repo, "add", NullableChild(id=10, parent_id=1), is_async=is_async)
    assert child_1.parent is parent_1
    cleared = await _call_repo(nullable_repo, "update", NullableChild(id=10, parent_id=None), is_async=is_async)
    assert cleared.parent_id is None
    assert cleared.parent is None
    assert parent_1.nullable_children == []

    # Re-link and clear nullable FK in place
    await _call_repo(nullable_repo, "update", NullableChild(id=10, parent_id=1), is_async=is_async)
    assert child_1.parent is parent_1
    child_1.parent_id = None
    cleared = await _call_repo(nullable_repo, "update", child_1, is_async=is_async)
    assert cleared.parent_id is None
    assert cleared.parent is None

    # Clear nullable relationship via transient instance and in place (must not restore old parent)
    await _call_repo(nullable_repo, "update", NullableChild(id=10, parent_id=1), is_async=is_async)
    cleared = await _call_repo(nullable_repo, "update", NullableChild(id=10, parent=None), is_async=is_async)
    assert cleared.parent is None
    assert cleared.parent_id is None

    await _call_repo(nullable_repo, "update", NullableChild(id=10, parent_id=1), is_async=is_async)
    child_1.parent = None
    cleared = await _call_repo(nullable_repo, "update", child_1, is_async=is_async)
    assert cleared.parent is None
    assert cleared.parent_id is None

    # Nullable FK with column default: raw repo.update ignores None, service.update clears to None
    default_child = await _call_repo(default_repo, "add", DefaultFkChild(id=20, parent_id=1), is_async=is_async)
    assert default_child.parent_id == 1
    assert default_child.parent is parent_1

    unchanged = await _call_repo(default_repo, "update", DefaultFkChild(id=20, parent_id=None), is_async=is_async)
    assert unchanged.parent_id == 1
    assert unchanged.parent is parent_1

    svc_cleared = await _call_repo(default_service, "update", {"parent_id": None}, item_id=20, is_async=is_async)
    assert svc_cleared.parent_id is None
    assert svc_cleared.parent is None

    # Non-nullable FK/relationship clearing raises IntegrityError without corrupting stored state
    req_child = await _call_repo(
        required_repo, "add", RequiredChild(id=30, name="orig", parent_id=1), is_async=is_async
    )
    with pytest.raises(IntegrityError):
        await _call_repo(required_repo, "update", RequiredChild(id=30, parent_id=None), is_async=is_async)  # type: ignore[arg-type]
    assert req_child.parent_id == 1
    assert req_child.parent is parent_1

    with pytest.raises(IntegrityError):
        await _call_repo(
            required_repo,
            "update",
            RequiredChild(id=30, name="mutated", parent=None),  # type: ignore[arg-type]
            is_async=is_async,
        )
    assert req_child.name == "orig"
    assert req_child.parent_id == 1
    assert req_child.parent is parent_1

    req_child.parent = None  # type: ignore[assignment]
    with pytest.raises(IntegrityError):
        await _call_repo(required_repo, "update", req_child, is_async=is_async)
    assert req_child.parent_id == 1
    assert req_child.parent is parent_1

    # In-place None on a non-nullable FK with a column default must still raise IntegrityError
    req_default = await _call_repo(
        required_default_repo, "add", RequiredDefaultChild(id=31, parent_id=1), is_async=is_async
    )
    req_default.parent_id = None  # type: ignore[assignment]
    with pytest.raises(IntegrityError):
        await _call_repo(required_default_repo, "update", req_default, is_async=is_async)
    assert req_default.parent is parent_1

    # Clearing a relationship backed by a PK column must raise IntegrityError without blanking PK
    profile = await _call_repo(profile_repo, "add", SharedPkProfile(parent_id=1, bio="orig"), is_async=is_async)
    assert profile.parent is parent_1
    with pytest.raises(IntegrityError):
        await _call_repo(
            profile_repo,
            "update",
            SharedPkProfile(parent_id=1, bio="mutated", parent=None),  # type: ignore[arg-type]
            is_async=is_async,
        )
    assert profile.parent_id == 1
    assert profile.bio == "orig"
    assert profile.parent is parent_1

    profile.parent = None  # type: ignore[assignment]
    with pytest.raises(IntegrityError):
        await _call_repo(profile_repo, "update", profile, is_async=is_async)
    assert profile.parent_id == 1
    assert profile.parent is parent_1


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_update_fk_edge_cases(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "edge_fk_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(back_populates="parent")

    class Child(Base):
        __tablename__ = "edge_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_fk: Mapped[int] = mapped_column("parent_col_id", ForeignKey("edge_fk_parents.id"))
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children", lazy="raise")
        parent_readonly: Mapped[Optional[Parent]] = relationship(viewonly=True)

    class Node(Base):
        __tablename__ = "edge_self_nodes"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("edge_self_nodes.id"), nullable=True)
        parent: Mapped[Optional[Node]] = relationship(remote_side="Node.id")

    class TenantParent(Base):
        __tablename__ = "edge_comp_parents"

        tenant_id: Mapped[int] = mapped_column(primary_key=True)
        id: Mapped[int] = mapped_column(primary_key=True)

    class TenantChild(Base):
        __tablename__ = "edge_comp_children"
        __table_args__ = (
            ForeignKeyConstraint(
                ["tenant_id", "parent_id"],
                ["edge_comp_parents.tenant_id", "edge_comp_parents.id"],
            ),
        )

        id: Mapped[int] = mapped_column(primary_key=True)
        tenant_id: Mapped[int]
        parent_id: Mapped[int]
        parent: Mapped[Optional[TenantParent]] = relationship()

    class BaseOwner(Base):
        __tablename__ = "edge_poly_base_owners"

        id: Mapped[int] = mapped_column(primary_key=True)
        kind: Mapped[str]
        __mapper_args__ = {"polymorphic_identity": "base", "polymorphic_on": "kind"}

    class SubOwner(BaseOwner):
        __tablename__ = "edge_poly_sub_owners"

        id: Mapped[int] = mapped_column(ForeignKey("edge_poly_base_owners.id"), primary_key=True)
        __mapper_args__ = {"polymorphic_identity": "sub"}

    class SubOwnedItem(Base):
        __tablename__ = "edge_poly_sub_items"

        id: Mapped[int] = mapped_column(primary_key=True)
        owner_id: Mapped[int] = mapped_column(ForeignKey("edge_poly_sub_owners.id"))
        owner: Mapped[Optional[SubOwner]] = relationship()

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)

    parent_0 = Parent(id=0)
    parent_1 = Parent(id=1)
    parent_2 = Parent(id=2)
    await _call_repo(parents, "add_many", [parent_0, parent_1, parent_2], is_async=is_async)

    child = await _call_repo(children, "add", Child(id=10, parent_fk=1), is_async=is_async)
    assert child.parent is parent_1
    assert child.parent_readonly is parent_1

    # Missing target parent in store unlinks stale parent and preserves new FK
    updated = await _call_repo(children, "update", Child(id=10, parent_fk=999), is_async=is_async)
    assert updated.parent_fk == 999
    assert updated.parent is None
    assert updated.parent_readonly is None
    assert parent_1.children == []

    # Falsy integer PK (0) relinks properly via FK and via relationship
    updated = await _call_repo(children, "update", Child(id=10, parent_fk=0), is_async=is_async)
    assert updated.parent_fk == 0
    assert updated.parent is parent_0
    assert updated.parent_readonly is parent_0
    assert parent_0.children == [child]

    # Transient update carrying unchanged stale parent alongside new FK switches to the new FK
    updated = await _call_repo(children, "update", Child(id=10, parent_fk=1, parent=parent_0), is_async=is_async)
    assert updated.parent_fk == 1
    assert updated.parent is parent_1
    assert updated.parent_readonly is parent_1
    assert parent_0.children == []
    assert parent_1.children == [child]

    # Transient update with relationship must not leak transient instance into parent_2.children
    transient = Child(id=10, parent=parent_2)
    updated = await _call_repo(children, "update", transient, is_async=is_async)
    assert updated is child
    assert updated.parent_fk == 2
    assert updated.parent is parent_2
    assert updated.parent_readonly is parent_2
    assert parent_2.children == [child]
    assert transient not in parent_2.children

    # Falsy integer PK (0) also syncs FK when updated via relationship
    updated = await _call_repo(children, "update", Child(id=10, parent=parent_0), is_async=is_async)
    assert updated.parent_fk == 0
    assert updated.parent is parent_0
    assert updated.parent_readonly is parent_0

    # Self-referential FK update and clear
    nodes = _make_mock_repo(Node, is_async=is_async)
    node_1 = await _call_repo(nodes, "add", Node(id=1), is_async=is_async)
    node_2 = await _call_repo(nodes, "add", Node(id=2), is_async=is_async)
    node_3 = await _call_repo(nodes, "add", Node(id=3, parent_id=1), is_async=is_async)
    assert node_3.parent is node_1
    await _call_repo(nodes, "update", Node(id=3, parent_id=2), is_async=is_async)
    assert node_3.parent_id == 2
    assert node_3.parent is node_2
    await _call_repo(nodes, "update", Node(id=3, parent_id=None), is_async=is_async)
    assert node_3.parent_id is None
    assert node_3.parent is None

    # Composite FK update
    comp_parents = _make_mock_repo(TenantParent, is_async=is_async)
    comp_children = _make_mock_repo(TenantChild, is_async=is_async)
    tp_1 = await _call_repo(comp_parents, "add", TenantParent(tenant_id=1, id=100), is_async=is_async)
    tp_2 = await _call_repo(comp_parents, "add", TenantParent(tenant_id=1, id=200), is_async=is_async)
    tc = await _call_repo(comp_children, "add", TenantChild(id=1, tenant_id=1, parent_id=100), is_async=is_async)
    assert tc.parent is tp_1

    updated_tc = await _call_repo(
        comp_children,
        "update",
        TenantChild(id=1, tenant_id=1, parent_id=200),
        is_async=is_async,
    )
    assert updated_tc.parent_id == 200
    assert updated_tc.parent is tp_2

    # Joined-table polymorphic subclass PK FK links on add() and relinks on update()
    sub_owners = _make_mock_repo(SubOwner, is_async=is_async)
    sub_items = _make_mock_repo(SubOwnedItem, is_async=is_async)
    sub_1 = await _call_repo(sub_owners, "add", SubOwner(id=1), is_async=is_async)
    sub_2 = await _call_repo(sub_owners, "add", SubOwner(id=2), is_async=is_async)
    sub_item = await _call_repo(sub_items, "add", SubOwnedItem(id=10, owner_id=1), is_async=is_async)
    assert sub_item.owner is sub_1

    updated_sub_item = await _call_repo(sub_items, "update", SubOwnedItem(id=10, owner_id=2), is_async=is_async)
    assert updated_sub_item.owner_id == 2
    assert updated_sub_item.owner is sub_2


def test_sync_mock_update_fk_matches_sqlite_parity(clear_mock_databases: None) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "parity_fk_parents"

        id: Mapped[int] = mapped_column(primary_key=True)

    class Child(Base):
        __tablename__ = "parity_fk_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parity_fk_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship()

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            sql_parents = SQLAlchemySyncRepository(session=session, model_type=Parent)
            sql_children = SQLAlchemySyncRepository(session=session, model_type=Child)
            mock_parents = SQLAlchemySyncMockRepository(session=_make_sync_session(), model_type=Parent)
            mock_children = SQLAlchemySyncMockRepository(session=_make_sync_session(), model_type=Child)

            for p_repo, c_repo in ((sql_parents, sql_children), (mock_parents, mock_children)):
                p_repo.add_many([Parent(id=1), Parent(id=2)])
                c_repo.add(Child(id=10, parent_id=1))

            sql_u1 = sql_children.update(Child(id=10, parent_id=2))
            mock_u1 = mock_children.update(Child(id=10, parent_id=2))
            assert (mock_u1.parent_id, mock_u1.parent.id if mock_u1.parent else None) == (
                sql_u1.parent_id,
                sql_u1.parent.id if sql_u1.parent else None,
            )

            sql_u2 = sql_children.update(Child(id=10, parent=None))
            mock_u2 = mock_children.update(Child(id=10, parent=None))
            assert (mock_u2.parent_id, mock_u2.parent) == (sql_u2.parent_id, sql_u2.parent)

            sql_u3 = sql_children.update(Child(id=10, parent_id=1))
            mock_u3 = mock_children.update(Child(id=10, parent_id=1))
            assert (mock_u3.parent_id, mock_u3.parent.id if mock_u3.parent else None) == (
                sql_u3.parent_id,
                sql_u3.parent.id if sql_u3.parent else None,
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_mixed_join_preserves_non_fk_column(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "mixed_join_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        tenant_id: Mapped[int] = mapped_column(default=100)

    class Child(Base):
        __tablename__ = "mixed_join_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("mixed_join_parents.id"))
        tenant_id: Mapped[int]
        parent: Mapped[Optional[Parent]] = relationship(
            primaryjoin=lambda: and_(Child.parent_id == Parent.id, Child.tenant_id == Parent.tenant_id),
            foreign_keys=lambda: [Child.parent_id],
        )

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)
    parent_1 = await _call_repo(parents, "add", Parent(id=1, tenant_id=100), is_async=is_async)
    parent_2 = await _call_repo(parents, "add", Parent(id=2, tenant_id=100), is_async=is_async)

    added = await _call_repo(
        children,
        "add",
        Child(id=1, parent_id=1, tenant_id=200, parent=parent_1),
        is_async=is_async,
    )
    assert added.parent_id == 1
    assert added.tenant_id == 200

    updated = await _call_repo(children, "update", Child(id=1, parent=parent_2), is_async=is_async)
    assert updated.parent_id == 2
    assert updated.tenant_id == 200


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_partial_composite_join_only_syncs_fk(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "partial_comp_parents"

        tenant_id: Mapped[int] = mapped_column(primary_key=True)
        id: Mapped[int] = mapped_column(primary_key=True)

    class Child(Base):
        __tablename__ = "partial_comp_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        tenant_id: Mapped[int] = mapped_column(nullable=False)
        parent_id: Mapped[Optional[int]] = mapped_column(nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(
            primaryjoin=lambda: and_(Child.tenant_id == Parent.tenant_id, foreign(Child.parent_id) == Parent.id),
        )

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)
    parent_t1 = await _call_repo(parents, "add", Parent(tenant_id=1, id=100), is_async=is_async)
    parent_t2 = await _call_repo(parents, "add", Parent(tenant_id=2, id=100), is_async=is_async)
    parent_t2_other = await _call_repo(parents, "add", Parent(tenant_id=2, id=200), is_async=is_async)

    explicit = await _call_repo(
        children,
        "add",
        Child(id=1, tenant_id=1, parent_id=100, parent=parent_t2_other),
        is_async=is_async,
    )
    assert explicit.tenant_id == 1
    assert explicit.parent_id == 200

    child = await _call_repo(children, "add", Child(id=2, tenant_id=1, parent_id=100), is_async=is_async)
    assert child.parent is parent_t1

    cleared = await _call_repo(children, "update", Child(id=2, parent=None), is_async=is_async)
    assert cleared.tenant_id == 1
    assert cleared.parent_id is None
    assert cleared.parent is None

    await _call_repo(children, "update", Child(id=2, parent_id=100), is_async=is_async)
    switched = await _call_repo(children, "update", Child(id=2, tenant_id=2), is_async=is_async)
    assert switched.tenant_id == 2
    assert switched.parent_id == 100
    assert switched.parent is parent_t2


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_parent_update_refreshes_viewonly_and_unidirectional_children(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "parent_refresh_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(back_populates="parent")
        uni_children: Mapped[list[UniChild]] = relationship()

    class Child(Base):
        __tablename__ = "parent_refresh_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parent_refresh_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(back_populates="children")
        parent_readonly: Mapped[Optional[Parent]] = relationship(viewonly=True)

    class UniChild(Base):
        __tablename__ = "parent_refresh_uni_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("parent_refresh_parents.id"), nullable=True)
        parent: Mapped[Optional[Parent]] = relationship(overlaps="uni_children")

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)
    uni_children = _make_mock_repo(UniChild, is_async=is_async)

    parent_1 = await _call_repo(parents, "add", Parent(id=1), is_async=is_async)
    parent_2 = await _call_repo(parents, "add", Parent(id=2), is_async=is_async)
    child = await _call_repo(children, "add", Child(id=10, parent_id=1), is_async=is_async)
    uni_child = await _call_repo(uni_children, "add", UniChild(id=20, parent_id=1), is_async=is_async)
    assert child.parent_readonly is parent_1
    assert uni_child.parent is parent_1

    await _call_repo(
        parents,
        "update",
        Parent(id=2, children=[child], uni_children=[uni_child]),
        is_async=is_async,
    )
    assert child.parent_id == 2
    assert child.parent is parent_2
    assert child.parent_readonly is parent_2
    assert uni_child.parent_id == 2
    assert uni_child.parent is parent_2


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
async def test_mock_repository_update_relationship_handles_exclude_properties_and_lazy_raise(
    clear_mock_databases: None,
    is_async: bool,
) -> None:
    class Base(DeclarativeBase):
        pass

    excluded_table = Table(
        "excl_prop_targets",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("parent_id", Integer, ForeignKey("excl_prop_parents.id")),
    )

    class ExcludedTarget(Base):
        __table__ = excluded_table
        __mapper_args__ = {"exclude_properties": ["parent_id"]}

    class Parent(Base):
        __tablename__ = "excl_prop_parents"

        id: Mapped[int] = mapped_column(primary_key=True)
        excluded_targets: Mapped[list[ExcludedTarget]] = relationship(
            primaryjoin=lambda: Parent.id == foreign(excluded_table.c.parent_id),
            viewonly=True,
        )
        profile: Mapped[Optional[Profile]] = relationship(back_populates="parent", lazy="raise", uselist=False)

    class Profile(Base):
        __tablename__ = "excl_prop_profiles"

        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("excl_prop_parents.id"))
        parent: Mapped[Optional[Parent]] = relationship(back_populates="profile")

    parents = _make_mock_repo(Parent, is_async=is_async)
    profiles = _make_mock_repo(Profile, is_async=is_async)

    parent_1 = await _call_repo(parents, "add", Parent(id=1), is_async=is_async)
    parent_2 = await _call_repo(parents, "add", Parent(id=2), is_async=is_async)

    profile = await _call_repo(profiles, "add", Profile(id=10, parent_id=1), is_async=is_async)
    assert profile.parent is parent_1

    updated = await _call_repo(profiles, "update", Profile(id=10, parent_id=2), is_async=is_async)
    assert updated.parent_id == 2
    assert updated.parent is parent_2


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "sync"])
@pytest.mark.parametrize("update_values", [{"parent_id": 1}, {}], ids=["same-fk", "name-only"])
async def test_mock_repository_dataclass_default_relationship_matches_sqlite(
    clear_mock_databases: None,
    is_async: bool,
    update_values: dict[str, Any],
) -> None:
    """SQLAlchemy 2.0 and 2.1 treat an implicit dataclass relationship default differently."""

    class Base(MappedAsDataclass, DeclarativeBase):
        pass

    class Parent(Base):
        __tablename__ = "dc_default_parents"

        id: Mapped[int] = mapped_column(primary_key=True)

    class Child(Base):
        __tablename__ = "dc_default_children"

        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(default="orig")
        parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("dc_default_parents.id"), default=None)
        parent: Mapped[Optional[Parent]] = relationship(default=None)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            session.execute(insert(Parent).values(id=1))
            session.execute(insert(Child).values(id=10, name="orig", parent_id=1))
            session.commit()

            sql_repo = SQLAlchemySyncRepository(session=session, model_type=Child)
            sql_repo.update(Child(id=10, name="renamed", **update_values))
            session.commit()
            session.expire_all()
            sql_row = session.get(Child, 10)
            assert sql_row is not None
            expected = (sql_row.parent_id, sql_row.parent.id if sql_row.parent else None)
    finally:
        engine.dispose()

    parents = _make_mock_repo(Parent, is_async=is_async)
    children = _make_mock_repo(Child, is_async=is_async)

    await _call_repo(parents, "add", Parent(id=1), is_async=is_async)
    child = await _call_repo(children, "add", Child(id=10, name="orig", parent_id=1), is_async=is_async)
    assert child.parent_id == 1

    updated = await _call_repo(
        children,
        "update",
        Child(id=10, name="renamed", **update_values),
        is_async=is_async,
    )
    assert (updated.parent_id, updated.parent.id if updated.parent else None) == expected

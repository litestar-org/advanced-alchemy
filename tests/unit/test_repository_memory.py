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
    ForeignKeyConstraint,
    Integer,
    Select,
    Table,
    and_,
    create_engine,
    insert,
    literal,
    select,
)
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedAsDataclass, Session, foreign, mapped_column, relationship

from advanced_alchemy.exceptions import IntegrityError, MultipleResultsFoundError
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository
from advanced_alchemy.repository._util import DEFAULT_ERROR_MESSAGE_TEMPLATES
from advanced_alchemy.repository.memory import (
    SQLAlchemyAsyncMockRepository,
    SQLAlchemySyncMockRepository,
)
from advanced_alchemy.repository.memory.base import InMemoryFilterEvaluator, MockDialect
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

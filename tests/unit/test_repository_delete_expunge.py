"""Tests for delete operations with auto_expunge.

This test module validates the fix for issue #514 where delete operations
with auto_expunge=True and auto_commit=True would fail with InvalidRequestError.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import ForeignKey, String, create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, backref, mapped_column, relationship

from advanced_alchemy import base
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


class ExpungeTestModel(base.UUIDAuditBase):
    """Test model for delete expunge tests."""


class ExpungeTestModelRepository(SQLAlchemyAsyncRepository[ExpungeTestModel]):
    """Async repository for ExpungeTestModel."""

    model_type = ExpungeTestModel


class ExpungeTestModelRepositorySync(SQLAlchemySyncRepository[ExpungeTestModel]):
    """Sync repository for ExpungeTestModel."""

    model_type = ExpungeTestModel


class TestExpungeDeletedObjects:
    """Test that _expunge() correctly handles deleted objects."""

    @pytest.fixture
    def mock_instance(self) -> MagicMock:
        """Create a mock instance for testing."""
        return MagicMock()

    def test_expunge_skips_deleted_objects_async(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() skips deleted objects to avoid InvalidRequestError.

        This is the core fix for issue #514.
        """
        # Setup: Mock session and repository
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=True)

        # Mock inspect to return deleted state
        mock_state = MagicMock()
        mock_state.deleted = True
        mocker.patch("advanced_alchemy.repository._async._get_instance_state", return_value=mock_state)

        # Call _expunge - should not raise, should not call session.expunge
        repo._expunge(mock_instance, auto_expunge=True)

        # Verify: expunge was NOT called (because object is deleted)
        session.expunge.assert_not_called()

    def test_expunge_calls_session_for_non_deleted_async(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() still calls session.expunge for non-deleted objects."""
        # Setup
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=True)

        # Mock inspect to return non-deleted, non-detached state
        mock_state = MagicMock()
        mock_state.deleted = False
        mock_state.detached = False
        mocker.patch("advanced_alchemy.repository._async._get_instance_state", return_value=mock_state)

        # Call _expunge - should call session.expunge
        repo._expunge(mock_instance, auto_expunge=True)

        # Verify: expunge WAS called (object not deleted and not detached)
        session.expunge.assert_called_once_with(mock_instance)

    def test_expunge_respects_auto_expunge_false_async(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() respects auto_expunge=False."""
        # Setup
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=False)

        # Mock inspect (shouldn't be called)
        mock_inspect = mocker.patch("advanced_alchemy.repository._async._get_instance_state")

        # Call _expunge with auto_expunge=False
        repo._expunge(mock_instance, auto_expunge=False)

        # Verify: Neither inspect nor expunge were called
        mock_inspect.assert_not_called()
        session.expunge.assert_not_called()

    def test_expunge_handles_none_state_async(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() handles inspect returning None gracefully."""
        # Setup
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=True)

        # Mock inspect to return None (edge case)
        mocker.patch("advanced_alchemy.repository._async._get_instance_state", return_value=None)

        # Call _expunge - should call session.expunge (no state check passes)
        result = repo._expunge(mock_instance, auto_expunge=True)  # type: ignore[func-returns-value]

        # Verify: expunge WAS called (None state doesn't have .deleted)
        session.expunge.assert_called_once_with(mock_instance)
        assert result is None

    def test_expunge_skips_detached_objects_async(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() skips detached objects.

        This handles the case where objects from DELETE...RETURNING have
        already been detached after commit.
        """
        # Setup
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=True)

        # Mock inspect to return detached state
        mock_state = MagicMock()
        mock_state.deleted = False
        mock_state.detached = True
        mocker.patch("advanced_alchemy.repository._async._get_instance_state", return_value=mock_state)

        # Call _expunge - should not call session.expunge
        result = repo._expunge(mock_instance, auto_expunge=True)  # type: ignore[func-returns-value]

        # Verify: expunge was NOT called (object is detached)
        session.expunge.assert_not_called()
        assert result is None

    def test_expunge_skips_deleted_objects_sync(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() skips deleted objects in sync repository."""
        # Setup
        session = MagicMock(spec=Session, bind=MagicMock())
        repo = ExpungeTestModelRepositorySync(session=session, auto_expunge=True)

        # Mock inspect to return deleted state
        mock_state = MagicMock()
        mock_state.deleted = True
        mocker.patch("advanced_alchemy.repository._sync._get_instance_state", return_value=mock_state)

        # Call _expunge - should not call session.expunge
        repo._expunge(mock_instance, auto_expunge=True)

        # Verify: expunge was NOT called
        session.expunge.assert_not_called()

    def test_expunge_calls_session_for_non_deleted_sync(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Test that _expunge() calls session.expunge for non-deleted objects in sync repo."""
        # Setup
        session = MagicMock(spec=Session, bind=MagicMock())
        repo = ExpungeTestModelRepositorySync(session=session, auto_expunge=True)

        # Mock inspect to return non-deleted, non-detached state
        mock_state = MagicMock()
        mock_state.deleted = False
        mock_state.detached = False
        mocker.patch("advanced_alchemy.repository._sync._get_instance_state", return_value=mock_state)

        # Call _expunge
        repo._expunge(mock_instance, auto_expunge=True)

        # Verify: expunge WAS called
        session.expunge.assert_called_once_with(mock_instance)


class TestDeleteMethodsStateChecking:
    """Test that delete methods interact correctly with the updated _expunge()."""

    @pytest.fixture
    def mock_instance(self) -> MagicMock:
        """Create a mock instance."""
        instance = MagicMock()
        instance.id = "test-id"
        return instance

    async def test_delete_with_auto_expunge_does_not_raise(
        self,
        mock_instance: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        """Integration test: delete() with auto_expunge=True should not raise InvalidRequestError.

        This is the high-level regression test for issue #514.
        """
        # Setup
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=True, auto_commit=True)

        # Mock get to return our instance (delete() calls get, not get_one)
        mocker.patch.object(repo, "get", new=AsyncMock(return_value=mock_instance))

        # Mock inspect to simulate deleted state after commit
        mock_state = MagicMock()
        mock_state.deleted = True
        mocker.patch("advanced_alchemy.repository._async._get_instance_state", return_value=mock_state)

        # Mock session.delete and commit
        session.delete = AsyncMock()
        session.commit = AsyncMock()

        # This should NOT raise InvalidRequestError
        result = await repo.delete("test-id")

        # Verify the instance was returned
        assert result == mock_instance

        # Verify session.expunge was NOT called (because object is deleted)
        session.expunge.assert_not_called()

    async def test_delete_many_with_auto_expunge_does_not_raise(
        self,
        mocker: MockerFixture,
    ) -> None:
        """Integration test: delete_many() with auto_expunge should not raise."""
        # Setup
        session = AsyncMock(spec=AsyncSession, bind=MagicMock())
        repo = ExpungeTestModelRepository(session=session, auto_expunge=True, auto_commit=True)

        instances = [MagicMock(id=f"id-{i}") for i in range(3)]

        # Mock _get_delete_many_statement to return a statement
        mocker.patch.object(repo, "_get_delete_many_statement", return_value=MagicMock())

        # Mock scalars to return instances - needs to be an async iterable
        async def mock_scalars(*args: Any, **kwargs: Any) -> Any:
            """Mock that returns an async iterable of instances."""

            class AsyncIterableResult:
                def __iter__(self) -> Any:
                    return iter(instances)

            return AsyncIterableResult()

        session.scalars = mock_scalars

        # Mock dialect to support returning
        repo._dialect.delete_returning = True

        # Mock inspect to simulate deleted state
        mock_state = MagicMock()
        mock_state.deleted = True
        mocker.patch("advanced_alchemy.repository._async._get_instance_state", return_value=mock_state)

        # This should NOT raise InvalidRequestError
        result = await repo.delete_many(["id-1", "id-2", "id-3"])

        # Verify instances were returned
        assert len(result) == 3

        # Verify session.expunge was NOT called for any instance
        session.expunge.assert_not_called()


def test_delete_many_invalidates_mapper_cache_on_late_backref() -> None:
    """Verify delete_many switches to ORM cascade delete after a late backref is configured."""

    class _LocalBase(DeclarativeBase):
        pass

    class _Parent(_LocalBase):
        __tablename__ = "delete_cache_parent"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    class _ParentRepo(SQLAlchemySyncRepository[_Parent]):
        model_type = _Parent

    engine = create_engine("sqlite:///:memory:")
    _LocalBase.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            repo = _ParentRepo(session=session)
            session.add(_Parent(id=1, name="warm"))
            session.commit()
            repo.delete_many([1])
            session.commit()

        class _Child(_LocalBase):
            __tablename__ = "delete_cache_child"
            id: Mapped[int] = mapped_column(primary_key=True)
            parent_id: Mapped[int] = mapped_column(ForeignKey("delete_cache_parent.id"))
            parent: Mapped[_Parent] = relationship(backref=backref("children", cascade="all, delete-orphan"))

        _LocalBase.registry.configure()
        _LocalBase.metadata.create_all(engine)

        with Session(engine) as session:
            parent = _Parent(id=2, name="with-child")
            child = _Child(id=10, parent=parent)
            session.add_all([parent, child])
            session.commit()

            repo = _ParentRepo(session=session)
            repo.delete_many([2])
            session.commit()

            assert session.scalars(select(_Parent)).all() == []
            assert session.scalars(select(_Child)).all() == []
    finally:
        engine.dispose()


def test_repository_init_does_not_configure_mappers() -> None:
    """Verify repository initialization does not force configure_mappers on forward-ref relationships."""

    class _IsolatedBase(DeclarativeBase):
        pass

    class _Owner(_IsolatedBase):
        __tablename__ = "repo_init_unconfigured_owner"
        id: Mapped[int] = mapped_column(primary_key=True)
        items: Mapped[list[_UnimportedItem]] = relationship()  # type: ignore[name-defined]  # noqa: F821

    class _OwnerRepo(SQLAlchemySyncRepository[_Owner]):
        model_type = _Owner

    try:
        repo = _OwnerRepo(session=MagicMock())
        assert repo.model_type is _Owner
        assert _Owner.__mapper__.configured is False
    finally:
        _IsolatedBase.registry.dispose()


@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("passive", [False, True], ids=["enable-cascade", "disable-passive-deletes"])
async def test_delete_many_uses_current_relationship_settings(tmp_path: Path, use_async: bool, passive: bool) -> None:
    """A second bulk delete must honor changes to an existing relationship."""

    class LocalBase(DeclarativeBase):
        pass

    class Child(LocalBase):
        __tablename__ = "child"
        id: Mapped[int] = mapped_column(primary_key=True)
        parent_id: Mapped[int] = mapped_column(ForeignKey("parent.id"))

    class Parent(LocalBase):
        __tablename__ = "parent"
        id: Mapped[int] = mapped_column(primary_key=True)
        children: Mapped[list[Child]] = relationship(
            cascade="all, delete-orphan" if passive else "save-update, merge", passive_deletes=passive
        )

    class SyncRepo(SQLAlchemySyncRepository[Parent]):
        model_type = Parent

    class AsyncRepo(SQLAlchemyAsyncRepository[Parent]):
        model_type = Parent

    path = tmp_path / "cascade.db"
    engine = create_engine(f"sqlite:///{path}")
    try:
        LocalBase.metadata.create_all(engine)
        with Session(engine) as session:
            session.add_all([Parent(id=1), Parent(id=2, children=[Child(id=10)])])
            session.commit()
            SyncRepo(session=session).delete_many([1], auto_commit=True)

        relation = Parent.__mapper__.relationships["children"]
        if passive:
            relation.passive_deletes = False
        else:
            relation.cascade = "all, delete-orphan"

        if use_async:
            async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
            try:
                async with AsyncSession(async_engine) as async_session:
                    await AsyncRepo(session=async_session).delete_many([2], auto_commit=True)
            finally:
                await async_engine.dispose()
        else:
            with Session(engine) as session:
                SyncRepo(session=session).delete_many([2], auto_commit=True)

        with Session(engine) as session:
            assert session.scalars(select(Parent)).all() == []
            assert session.scalars(select(Child)).all() == []
    finally:
        LocalBase.registry.dispose()
        engine.dispose()

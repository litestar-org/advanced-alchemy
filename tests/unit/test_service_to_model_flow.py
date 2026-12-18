"""Unit tests for service model conversion flow.

These tests verify that update input types are routed through to_model(data, "update")
and the update lifecycle hook before persistence. They also cover service-level
input normalization before repository delegation.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import sys
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Generic, Optional, Protocol, TypeVar, Union, cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedAsDataclass, Session, mapped_column
from sqlalchemy.pool import StaticPool
from typing_extensions import TypedDict

import advanced_alchemy.service._util as service_util
from advanced_alchemy.base import UUIDAuditBase
from advanced_alchemy.exceptions import AdvancedAlchemyError, ImproperConfigurationError, IntegrityError
from advanced_alchemy.filters import CursorFilter
from advanced_alchemy.repository import (
    SQLAlchemyAsyncRepository,
    SQLAlchemyAsyncRepositoryProtocol,
    SQLAlchemyAsyncSlugRepository,
    SQLAlchemyAsyncSlugRepositoryProtocol,
    SQLAlchemySyncRepository,
    SQLAlchemySyncRepositoryProtocol,
    SQLAlchemySyncSlugRepository,
    SQLAlchemySyncSlugRepositoryProtocol,
)
from advanced_alchemy.repository._util import get_primary_key_info, supports_partial_hydration
from advanced_alchemy.repository.memory import (
    SQLAlchemyAsyncMockRepository,
    SQLAlchemyAsyncMockSlugRepository,
    SQLAlchemySyncMockRepository,
    SQLAlchemySyncMockSlugRepository,
)
from advanced_alchemy.repository.typing import PrimaryKeyType
from advanced_alchemy.service import (
    OffsetPagination,
    ResultConverter,
    SchemaDumpConfig,
    SQLAlchemyAsyncRepositoryReadService,
    SQLAlchemyAsyncRepositoryService,
    SQLAlchemySyncRepositoryReadService,
    SQLAlchemySyncRepositoryService,
)
from advanced_alchemy.typing import UUID_UTILS_INSTALLED, DecodeError, UUIDUtils, ValidationError
from advanced_alchemy.utils.serialization import ATTRS_INSTALLED, MSGSPEC_INSTALLED, PYDANTIC_INSTALLED, ModelDictT
from tests.helpers import maybe_async

pytestmark = [pytest.mark.unit]


class MockModel(UUIDAuditBase):
    """Minimal SQLAlchemy model for service flow tests."""

    name: Mapped[str] = mapped_column(String(length=100))  # pyright: ignore[reportUninitializedInstanceVariable]
    dob: Mapped[Optional[dt.date]] = mapped_column(nullable=True)  # pyright: ignore[reportUninitializedInstanceVariable]


class MockRepository(SQLAlchemyAsyncRepository[MockModel]):
    """Mock repository for testing."""

    model_type = MockModel

    def __init__(self) -> None:
        # Don't call super().__init__ to avoid needing session
        self.model_type = MockModel
        self.id_attribute = "id"
        # Initialize PK info for composite PK support
        self._pk_columns, self._pk_attr_names = get_primary_key_info(MockModel)


class MockSyncRepository(SQLAlchemySyncRepository[MockModel]):
    """Mock sync repository for testing."""

    model_type = MockModel

    def __init__(self) -> None:
        # Don't call super().__init__ to avoid needing session
        self.model_type = MockModel
        self.id_attribute = "id"
        # Initialize PK info for composite PK support
        self._pk_columns, self._pk_attr_names = get_primary_key_info(MockModel)


class TrackingService(SQLAlchemyAsyncRepositoryService[MockModel, MockRepository]):
    """Service that tracks to_model() calls for testing."""

    repository_type = MockRepository

    def __init__(self) -> None:
        self._repository = MockRepository()
        mock_model = MockModel()
        mock_model.id = "existing-id"  # type: ignore[assignment]
        mock_model.name = "existing"
        mock_model.dob = None  # type: ignore[assignment]
        self._repository.get = AsyncMock(return_value=mock_model)  # type: ignore[method-assign]
        self._repository.update = AsyncMock(side_effect=lambda data, **kwargs: data)  # type: ignore[method-assign]

        self.to_model_calls: list[tuple[Any, Optional[str]]] = []
        self.to_model_on_update_calls: list[Any] = []

    @property
    def repository(self) -> MockRepository:
        """Return mock repository."""
        return self._repository

    async def to_model(
        self,
        data: ModelDictT[MockModel],
        operation: Optional[str] = None,
        schema_dump_config: Optional[SchemaDumpConfig] = None,
    ) -> MockModel:
        """Track to_model calls."""
        self.to_model_calls.append((data, operation))
        return await super().to_model(data, operation, schema_dump_config=schema_dump_config)

    async def to_model_on_update(self, data: ModelDictT[MockModel]) -> ModelDictT[MockModel]:
        """Track to_model_on_update calls."""
        self.to_model_on_update_calls.append(data)
        return await super().to_model_on_update(data)


class TrackingSyncService(SQLAlchemySyncRepositoryService[MockModel, MockSyncRepository]):
    """Sync service that tracks to_model() calls for testing."""

    repository_type = MockSyncRepository

    def __init__(self) -> None:
        self._repository = MockSyncRepository()
        mock_model = MockModel()
        mock_model.id = "existing-id"  # type: ignore[assignment]
        mock_model.name = "existing"
        mock_model.dob = None  # type: ignore[assignment]
        self._repository.get = MagicMock(return_value=mock_model)  # type: ignore[method-assign]
        self._repository.update = MagicMock(side_effect=lambda data, **kwargs: data)  # type: ignore[method-assign]

        self.to_model_calls: list[tuple[Any, Optional[str]]] = []
        self.to_model_on_update_calls: list[Any] = []

    @property
    def repository(self) -> MockSyncRepository:
        """Return mock repository."""
        return self._repository

    def to_model(
        self,
        data: ModelDictT[MockModel],
        operation: Optional[str] = None,
        schema_dump_config: Optional[SchemaDumpConfig] = None,
    ) -> MockModel:
        """Track to_model calls."""
        self.to_model_calls.append((data, operation))
        return super().to_model(data, operation, schema_dump_config=schema_dump_config)

    def to_model_on_update(self, data: ModelDictT[MockModel]) -> ModelDictT[MockModel]:
        """Track to_model_on_update calls."""
        self.to_model_on_update_calls.append(data)
        return super().to_model_on_update(data)


# Tests for async service


@pytest.mark.asyncio
async def test_delete_many_passes_id_only_input_through_without_copying() -> None:
    """Id-only delete_many() input should keep the existing bulk-delete fast path."""
    service = TrackingService()
    captured: dict[str, Any] = {}

    async def delete_many(item_ids: list[Any], **_: Any) -> list[MockModel]:
        captured["item_ids"] = item_ids
        return []

    service.repository.delete_many = AsyncMock(side_effect=delete_many)  # type: ignore[method-assign]

    item_ids: list[PrimaryKeyType] = ["first-id", "second-id"]
    await service.delete_many(item_ids)

    assert captured["item_ids"] is item_ids


@pytest.mark.asyncio
async def test_update_dict_calls_to_model_with_operation() -> None:
    """Test that update() with dict data calls to_model(data, 'update')."""
    service = TrackingService()

    # Update with dict data and item_id
    await service.update({"name": "Updated Name"}, item_id="test-id")

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert data == {"name": "Updated Name"}

    # Verify to_model_on_update was also called (via operation_map)
    assert len(service.to_model_on_update_calls) == 1


@pytest.mark.asyncio
async def test_update_model_instance_calls_to_model_with_operation() -> None:
    """Test that update() with model instance calls to_model(data, 'update')."""
    service = TrackingService()

    # Update with model instance
    model = MockModel()
    model.id = "test-id"  # type: ignore[assignment]
    model.name = "Updated Name"
    await service.update(model)

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert data is model


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
@pytest.mark.asyncio
async def test_update_pydantic_calls_to_model_with_operation() -> None:
    """Test that update() with Pydantic data calls to_model(data, 'update')."""
    from pydantic import BaseModel

    class AuthorSchema(BaseModel):
        name: str

    service = TrackingService()

    # Update with Pydantic model
    schema = AuthorSchema(name="Updated Name")
    await service.update(schema, item_id="test-id")

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert isinstance(data, AuthorSchema)


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
@pytest.mark.asyncio
async def test_update_pydantic_per_call_schema_dump_config_includes_unset_defaults() -> None:
    """Per-call schema_dump_config should include Pydantic defaults when exclude_unset is disabled."""
    from pydantic import BaseModel

    default_dob = dt.date(2000, 1, 1)

    class AuthorSchema(BaseModel):
        name: str
        dob: dt.date = default_dob

    service = TrackingService()

    result = await service.update(
        AuthorSchema(name="Updated Name"),
        item_id="test-id",
        schema_dump_config=SchemaDumpConfig(exclude_unset=False),
    )

    assert result.name == "Updated Name"
    assert result.dob == default_dob


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
@pytest.mark.asyncio
async def test_update_pydantic_class_schema_dump_config_includes_unset_defaults() -> None:
    """Service class schema_dump_config should apply when no per-call override is passed."""
    from pydantic import BaseModel

    default_dob = dt.date(2000, 1, 1)

    class AuthorSchema(BaseModel):
        name: str
        dob: dt.date = default_dob

    class IncludeUnsetDefaultsService(TrackingService):
        schema_dump_config = SchemaDumpConfig(exclude_unset=False)

    service = IncludeUnsetDefaultsService()

    result = await service.update(AuthorSchema(name="Updated Name"), item_id="test-id")

    assert result.name == "Updated Name"
    assert result.dob == default_dob


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
@pytest.mark.asyncio
async def test_update_pydantic_per_call_schema_dump_config_does_not_leak() -> None:
    """A per-call schema_dump_config override should not affect later service calls."""
    from pydantic import BaseModel

    default_dob = dt.date(2000, 1, 1)

    class AuthorSchema(BaseModel):
        name: str
        dob: dt.date = default_dob

    service = TrackingService()
    first_existing = MockModel()
    first_existing.id = "first-id"  # type: ignore[assignment]
    first_existing.name = "first"
    first_existing.dob = None  # type: ignore[assignment]
    second_existing = MockModel()
    second_existing.id = "second-id"  # type: ignore[assignment]
    second_existing.name = "second"
    second_existing.dob = None  # type: ignore[assignment]
    service.repository.get = AsyncMock(side_effect=[first_existing, second_existing])  # type: ignore[method-assign]

    first_result = await service.update(
        AuthorSchema(name="First Updated"),
        item_id="first-id",
        schema_dump_config=SchemaDumpConfig(exclude_unset=False),
    )
    second_result = await service.update(AuthorSchema(name="Second Updated"), item_id="second-id")

    assert first_result.dob == default_dob
    assert second_result.name == "Second Updated"
    assert second_result.dob is None


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
@pytest.mark.asyncio
async def test_update_msgspec_calls_to_model_with_operation() -> None:
    """Test that update() with msgspec data calls to_model(data, 'update')."""
    import msgspec

    class AuthorStruct(msgspec.Struct):
        name: str

    service = TrackingService()

    # Update with msgspec struct
    struct = AuthorStruct(name="Updated Name")
    await service.update(struct, item_id="test-id")

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert isinstance(data, AuthorStruct)


@pytest.mark.skipif(not ATTRS_INSTALLED, reason="attrs not installed")
@pytest.mark.asyncio
async def test_update_attrs_calls_to_model_with_operation() -> None:
    """Test that update() with attrs data calls to_model(data, 'update')."""
    from attrs import define

    @define
    class AuthorAttrs:
        name: str

    service = TrackingService()

    # Update with attrs instance
    attrs_obj = AuthorAttrs(name="Updated Name")
    await service.update(attrs_obj, item_id="test-id")

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert isinstance(data, AuthorAttrs)


@pytest.mark.asyncio
async def test_update_operation_map_routes_to_to_model_on_update() -> None:
    """Test that to_model() with operation='update' routes to to_model_on_update()."""
    service = TrackingService()

    # Update with dict data
    await service.update({"name": "updated"}, item_id="test-id")

    # Verify both methods were called
    assert len(service.to_model_calls) == 1
    assert len(service.to_model_on_update_calls) == 1

    # Verify operation_map routing worked
    _, operation = service.to_model_calls[0]
    assert operation == "update"


@pytest.mark.asyncio
async def test_update_propagates_with_for_update_flag() -> None:
    """Ensure the async service forwards locking hints directly to repository.update without a duplicate get()."""

    service = TrackingService()
    await service.update({"name": "updated"}, item_id="test-id", with_for_update=True)

    get_mock = cast(AsyncMock, service.repository.get)
    get_mock.assert_not_awaited()
    update_mock = cast(AsyncMock, service.repository.update)
    update_mock.assert_awaited_once()
    assert update_mock.call_args.kwargs["with_for_update"] is True


# Tests for sync service


def test_sync_delete_many_passes_id_only_input_through_without_copying() -> None:
    """Sync id-only delete_many() input should keep the existing bulk-delete fast path."""
    service = TrackingSyncService()
    captured: dict[str, Any] = {}

    def delete_many(item_ids: list[Any], **_: Any) -> list[MockModel]:
        captured["item_ids"] = item_ids
        return []

    service.repository.delete_many = MagicMock(side_effect=delete_many)  # type: ignore[method-assign]

    item_ids: list[PrimaryKeyType] = ["first-id", "second-id"]
    service.delete_many(item_ids)

    assert captured["item_ids"] is item_ids


def test_sync_delete_many_resolves_model_instances_before_delegating() -> None:
    """Sync delete_many() should resolve model instances to primary key values."""
    service = TrackingSyncService()
    captured: dict[str, Any] = {}

    def delete_many(item_ids: list[Any], **_: Any) -> list[MockModel]:
        captured["item_ids"] = item_ids
        return []

    service.repository.delete_many = MagicMock(side_effect=delete_many)  # type: ignore[method-assign]

    model = MockModel()
    model.id = "model-id"  # type: ignore[assignment]
    item_ids = cast("list[PrimaryKeyType]", [model, "raw-id"])
    service.delete_many(item_ids)

    assert captured["item_ids"] == ["model-id", "raw-id"]
    assert captured["item_ids"] is not item_ids


def test_sync_update_dict_calls_to_model_with_operation() -> None:
    """Test that sync update() with dict data calls to_model(data, 'update')."""
    service = TrackingSyncService()

    # Update with dict data and item_id
    service.update({"name": "Updated Name"}, item_id="test-id")

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert data == {"name": "Updated Name"}

    # Verify to_model_on_update was also called (via operation_map)
    assert len(service.to_model_on_update_calls) == 1


def test_sync_update_model_instance_calls_to_model_with_operation() -> None:
    """Test that sync update() with model instance calls to_model(data, 'update')."""
    service = TrackingSyncService()

    # Update with model instance
    model = MockModel()
    model.id = "test-id"  # type: ignore[assignment]
    model.name = "Updated Name"
    service.update(model)

    # Verify to_model was called with operation="update"
    assert len(service.to_model_calls) == 1
    data, operation = service.to_model_calls[0]
    assert operation == "update"
    assert data is model


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
def test_sync_update_pydantic_per_call_schema_dump_config_includes_unset_defaults() -> None:
    """Sync services should honor per-call schema_dump_config for Pydantic defaults."""
    from pydantic import BaseModel

    default_dob = dt.date(2000, 1, 1)

    class AuthorSchema(BaseModel):
        name: str
        dob: dt.date = default_dob

    service = TrackingSyncService()

    result = service.update(
        AuthorSchema(name="Updated Name"),
        item_id="test-id",
        schema_dump_config=SchemaDumpConfig(exclude_unset=False),
    )

    assert result.name == "Updated Name"
    assert result.dob == default_dob


def test_sync_update_propagates_with_for_update_flag() -> None:
    """Ensure the sync service forwards the locking flag directly to repository.update without a duplicate get()."""

    service = TrackingSyncService()
    service.update({"name": "updated"}, item_id="test-id", with_for_update=True)

    get_mock = cast(MagicMock, service.repository.get)
    get_mock.assert_not_called()
    update_mock = cast(MagicMock, service.repository.update)
    update_mock.assert_called_once()
    assert update_mock.call_args.kwargs["with_for_update"] is True


@pytest.mark.asyncio
async def test_update_invokes_overridden_to_model_on_update() -> None:
    """An overridden update lifecycle hook should be invoked during update conversion."""

    class UpdateHookService(SQLAlchemyAsyncRepositoryService[MockModel, MockRepository]):
        repository_type = MockRepository

        def __init__(self) -> None:
            self._repository = MockRepository()
            mock_model = MockModel()
            mock_model.id = "test-id"  # type: ignore[assignment]
            mock_model.name = "Old Name"
            self._repository.get = AsyncMock(return_value=mock_model)  # type: ignore[method-assign]
            self._repository.update = AsyncMock(side_effect=lambda data, **kwargs: data)  # type: ignore[method-assign]
            self.update_hook_called = False

        @property
        def repository(self) -> MockRepository:
            return self._repository

        async def to_model_on_update(self, data: ModelDictT[MockModel]) -> ModelDictT[MockModel]:
            self.update_hook_called = True
            return await super().to_model_on_update(data)

    service = UpdateHookService()
    await service.update({"name": "Updated Name"}, item_id="test-id")

    assert service.update_hook_called


@pytest.mark.asyncio
async def test_update_without_item_id_uses_model_id() -> None:
    """Test update without item_id uses ID from model instance."""
    service = TrackingService()

    model = MockModel()
    model.id = "model-id"  # type: ignore[assignment]
    model.name = "Updated Name"
    await service.update(model)

    assert len(service.to_model_calls) == 1


@pytest.mark.asyncio
async def test_update_preserves_existing_instance_attributes() -> None:
    """Test that update with item_id sets the ID on the partial model without touching unset attributes."""
    service = TrackingService()

    result = await service.update({"name": "New Name"}, item_id="test-id")
    state = sa_inspect(result)

    assert result.name == "New Name"
    assert result.id == "test-id"
    assert state is not None
    assert "dob" not in state.dict
    cast(AsyncMock, service.repository.get).assert_not_awaited()


def test_sync_update_preserves_existing_instance_attributes() -> None:
    """Test that sync update with item_id sets the ID on the partial model without touching unset attributes."""
    service = TrackingSyncService()

    result = service.update({"name": "New Name"}, item_id="test-id")
    state = sa_inspect(result)

    assert result.name == "New Name"
    assert result.id == "test-id"
    assert state is not None
    assert "dob" not in state.dict
    cast(MagicMock, service.repository.get).assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("service_cls", "mock_cls"),
    [(TrackingService, AsyncMock), (TrackingSyncService, MagicMock)],
)
@pytest.mark.parametrize("lookup_id", ["existing-id", "missing-id"])
async def test_service_get_or_none_delegates_to_repository(
    service_cls: type[Union[TrackingService, TrackingSyncService]],
    mock_cls: type[Union[AsyncMock, MagicMock]],
    lookup_id: str,
) -> None:
    """Ensure sync and async service get_or_none forward lookups without error_messages."""
    service = service_cls()
    sentinel = MockModel()
    sentinel.id = "existing-id"  # type: ignore[assignment]
    expected = sentinel if lookup_id == "existing-id" else None
    mock_get_or_none = mock_cls(return_value=expected)
    service.repository.get_or_none = mock_get_or_none  # type: ignore[method-assign]

    result = await maybe_async(service.get_or_none(lookup_id))

    assert result is expected
    mock_get_or_none.assert_called_once()
    assert mock_get_or_none.call_args.kwargs["item_id"] == lookup_id
    assert "error_messages" not in mock_get_or_none.call_args.kwargs


def test_service_generic_subclass_auto_binds_repository_type() -> None:
    """Service subclasses bind repository_type and model_type from generic type arguments."""

    class AutoAsyncService(SQLAlchemyAsyncRepositoryService[MockModel]):
        pass

    class AutoSyncService(SQLAlchemySyncRepositoryService[MockModel]):
        pass

    class CustomAsyncRepo(SQLAlchemyAsyncRepository[MockModel]):
        pass

    class CustomSyncRepo(SQLAlchemySyncRepository[MockModel]):
        pass

    class CustomRepoAsyncService(SQLAlchemyAsyncRepositoryService[MockModel, CustomAsyncRepo]):
        pass

    class CustomRepoSyncService(SQLAlchemySyncRepositoryService[MockModel, CustomSyncRepo]):
        pass

    class ParametricSlugAsyncService(
        SQLAlchemyAsyncRepositoryService[MockModel, SQLAlchemyAsyncSlugRepository[MockModel]]
    ):
        pass

    class ParametricSlugSyncService(
        SQLAlchemySyncRepositoryService[MockModel, SQLAlchemySyncSlugRepository[MockModel]]
    ):
        pass

    async_session = AsyncMock(spec=AsyncSession, bind=MagicMock(), info={})
    sync_session = MagicMock(spec=Session, bind=MagicMock(), info={})

    auto_async_svc = AutoAsyncService(session=async_session)
    auto_sync_svc = AutoSyncService(session=sync_session)
    custom_async_svc = CustomRepoAsyncService(session=async_session)
    custom_sync_svc = CustomRepoSyncService(session=sync_session)
    slug_async_svc = ParametricSlugAsyncService(session=async_session)
    slug_sync_svc = ParametricSlugSyncService(session=sync_session)

    assert AutoAsyncService._model_type is MockModel
    assert isinstance(auto_async_svc.repository, SQLAlchemyAsyncRepository)
    assert auto_async_svc.repository.model_type is MockModel

    assert AutoSyncService._model_type is MockModel
    assert isinstance(auto_sync_svc.repository, SQLAlchemySyncRepository)
    assert auto_sync_svc.repository.model_type is MockModel

    assert isinstance(custom_async_svc.repository, CustomAsyncRepo)
    assert custom_async_svc.repository.model_type is MockModel

    assert isinstance(custom_sync_svc.repository, CustomSyncRepo)
    assert custom_sync_svc.repository.model_type is MockModel

    assert isinstance(slug_async_svc.repository, SQLAlchemyAsyncSlugRepository)
    assert slug_async_svc.repository.model_type is MockModel

    assert isinstance(slug_sync_svc.repository, SQLAlchemySyncSlugRepository)
    assert slug_sync_svc.repository.model_type is MockModel

    direct_async_service: SQLAlchemyAsyncRepositoryService[MockModel] = SQLAlchemyAsyncRepositoryService(
        session=async_session,
        model_type=MockModel,
    )
    direct_sync_service: SQLAlchemySyncRepositoryService[MockModel] = SQLAlchemySyncRepositoryService(
        session=sync_session,
        model_type=MockModel,
    )

    assert isinstance(direct_async_service.repository, SQLAlchemyAsyncRepository)
    assert direct_async_service.repository.model_type is MockModel
    assert isinstance(direct_sync_service.repository, SQLAlchemySyncRepository)
    assert direct_sync_service.repository.model_type is MockModel

    class MockAsyncOverrideRepo(SQLAlchemyAsyncMockRepository[MockModel]):
        pass

    class MockSyncOverrideRepo(SQLAlchemySyncMockRepository[MockModel]):
        pass

    mock_async_svc = AutoAsyncService(session=async_session, repository_type=MockAsyncOverrideRepo)
    mock_sync_svc = AutoSyncService(session=sync_session, repository_type=MockSyncOverrideRepo)
    assert isinstance(mock_async_svc.repository, MockAsyncOverrideRepo)
    assert isinstance(mock_sync_svc.repository, MockSyncOverrideRepo)


def test_inherited_repository_type_survives_extra_generic_parameters() -> None:
    """Service subclasses with custom or reordered generic parameters resolve mapped models and preserve repository_type."""
    model_var = TypeVar("model_var")
    schema_var = TypeVar("schema_var")

    class BaseService(SQLAlchemySyncRepositoryService[model_var], Generic[model_var, schema_var]):  # type: ignore[type-var]
        pass

    class ParentService(BaseService[MockModel, dict[str, Any]]):
        repository_type = MockSyncRepository

    class LeafService(ParentService):
        pass

    class ReorderedBaseService(SQLAlchemySyncRepositoryService[model_var], Generic[schema_var, model_var]):  # type: ignore[type-var]
        pass

    class ReorderedLeafService(ReorderedBaseService[dict[str, Any], MockModel]):
        pass

    reordered_repo_type = getattr(ReorderedLeafService, "repository_type", None)
    assert LeafService.repository_type is MockSyncRepository
    assert ReorderedLeafService._model_type is MockModel
    assert reordered_repo_type is not None
    assert issubclass(reordered_repo_type, SQLAlchemySyncRepository)
    assert getattr(reordered_repo_type, "model_type", None) is MockModel
    assert reordered_repo_type.__module__ == __name__


class DataclassMappedBase(MappedAsDataclass, DeclarativeBase):
    """Base for dataclass-mapped service update tests."""


class DataclassMappedArticle(DataclassMappedBase):
    """Dataclass-mapped model with required, nullable, and default columns."""

    __tablename__ = "service_dataclass_article"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    title: Mapped[str]
    status: Mapped[str] = mapped_column(default="draft")
    subtitle: Mapped[Optional[str]] = mapped_column(default="default-sub", nullable=True)
    server_tag: Mapped[Optional[str]] = mapped_column(default=None, server_default="srv-tag", nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(default=None, nullable=True)


class DataclassMappedArticleService(SQLAlchemySyncRepositoryService[DataclassMappedArticle]):
    """Auto-bound sync service for DataclassMappedArticle."""


def test_dataclass_mapped_model_partial_update_and_explicit_none() -> None:
    """Service item_id updates write explicit None while repository instance updates preserve defaults silently."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    DataclassMappedBase.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            service = DataclassMappedArticleService(session=session)
            article = DataclassMappedArticle(
                title="Initial",
                status="published",
                subtitle="custom-sub",
                server_tag="keep-srv",
                notes="keep-me",
            )
            session.add(article)
            session.commit()
            article_id = article.id

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                updated = service.update({"title": "Renamed"}, item_id=article_id, auto_commit=True)
                assert updated.title == "Renamed"
                assert updated.status == "published"
                assert updated.subtitle == "custom-sub"
                assert updated.server_tag == "keep-srv"
                assert updated.notes == "keep-me"

                repo_input = DataclassMappedArticle(title="Repo Renamed", status="published")
                repo_input.id = article_id
                repo_updated = service.repository.update(repo_input, auto_commit=True)
                assert repo_updated.title == "Repo Renamed"
                assert repo_updated.server_tag == "keep-srv"

                cleared = service.update({"subtitle": None, "notes": None}, item_id=article_id, auto_commit=True)
                assert cleared.title == "Repo Renamed"
                assert cleared.status == "published"
                assert cleared.subtitle is None
                assert cleared.notes is None
                assert not [w for w in caught if issubclass(w.category, DeprecationWarning)]

            with pytest.raises(IntegrityError):
                service.update({"status": None}, item_id=article_id, auto_commit=True)
            session.rollback()

            with pytest.raises(IntegrityError):
                service.update({"title": None}, item_id=article_id, auto_commit=True)
    finally:
        engine.dispose()


class CustomInitBase(DeclarativeBase):
    """Base for models with constructor-derived attributes."""


class DefaultInitArticle(CustomInitBase):
    """Model using the default declarative constructor."""

    __tablename__ = "service_default_init_article"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


class SluggedArticle(CustomInitBase):
    """Model whose constructor derives ``slug`` from ``name``."""

    __tablename__ = "service_slugged_article"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    slug: Mapped[str]
    body: Mapped[Optional[str]] = mapped_column(nullable=True)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if "name" in kwargs:
            self.slug = str(kwargs["name"]).lower().replace(" ", "-")


class SluggedArticleService(SQLAlchemySyncRepositoryService[SluggedArticle]):
    """Auto-bound sync service for SluggedArticle."""


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        pytest.param(DefaultInitArticle, True, id="declarative-constructor"),
        pytest.param(DataclassMappedArticle, True, id="mapped-as-dataclass"),
        pytest.param(SluggedArticle, False, id="custom-init"),
    ],
)
def test_supports_partial_hydration(model: type[Any], expected: bool) -> None:
    """Partial hydration applies only when the model constructor has no side effects to preserve."""
    assert supports_partial_hydration(model) is expected


def test_custom_init_model_update_applies_constructor_side_effects() -> None:
    """Updates on models with a custom ``__init__`` still apply constructor-derived attributes."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    CustomInitBase.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            service = SluggedArticleService(session=session)
            session.add(SluggedArticle(id=1, name="First Post", body="keep-me"))
            session.commit()

            updated = service.update({"name": "Renamed Post"}, item_id=1, auto_commit=True)
            assert updated.name == "Renamed Post"
            assert updated.slug == "renamed-post"
            assert updated.body == "keep-me"
    finally:
        engine.dispose()


@pytest.mark.parametrize("use_config", [False, True])
async def test_service_new_preserves_custom_constructor(use_config: bool) -> None:
    """Inherited factories preserve constructors predating the model/repository overrides."""

    class LegacyAsyncService(SQLAlchemyAsyncRepositoryService[MockModel]):
        def __init__(
            self,
            session: Any,
            statement: Any = None,
            error_messages: Any = None,
            load: Any = None,
            execution_options: Any = None,
            uniquify: Any = None,
            count_with_window_function: Any = None,
        ) -> None:
            super().__init__(session=session)

    class LegacySyncService(SQLAlchemySyncRepositoryService[MockModel]):
        def __init__(
            self,
            session: Any,
            statement: Any = None,
            error_messages: Any = None,
            load: Any = None,
            execution_options: Any = None,
            uniquify: Any = None,
            count_with_window_function: Any = None,
        ) -> None:
            super().__init__(session=session)

    async_session = AsyncMock(spec=AsyncSession, bind=MagicMock(), info={})
    sync_session = MagicMock(spec=Session, bind=MagicMock(), info={})
    async_config = MagicMock()
    async_config.get_session.return_value.__aenter__.return_value = async_session
    sync_config = MagicMock()
    sync_config.get_session.return_value.__enter__.return_value = sync_session
    async_options: dict[str, Any] = {"config": async_config} if use_config else {"session": async_session}
    sync_options: dict[str, Any] = {"config": sync_config} if use_config else {"session": sync_session}
    async with LegacyAsyncService.new(**async_options) as svc:
        assert svc.repository.session is async_session
    with LegacySyncService.new(**sync_options) as svc_sync:
        assert svc_sync.repository.session is sync_session


async def test_service_new_explicit_overrides() -> None:
    """Factory overrides still reach the constructed service in sync and async mode."""
    async_session = AsyncMock(spec=AsyncSession, bind=MagicMock(), info={})
    sync_session = MagicMock(spec=Session, bind=MagicMock(), info={})
    async with SQLAlchemyAsyncRepositoryService.new(
        session=async_session, model_type=MockModel, repository_type=SQLAlchemyAsyncMockRepository
    ) as svc:
        assert isinstance(svc.repository, SQLAlchemyAsyncMockRepository)
        assert svc.repository.model_type is MockModel
    with SQLAlchemySyncRepositoryService.new(
        session=sync_session, model_type=MockModel, repository_type=SQLAlchemySyncMockRepository
    ) as svc_sync:
        assert isinstance(svc_sync.repository, SQLAlchemySyncMockRepository)
        assert svc_sync.repository.model_type is MockModel


@pytest.mark.parametrize(
    ("service_base", "repo_base"),
    [
        (SQLAlchemyAsyncRepositoryService, SQLAlchemyAsyncRepository),
        (SQLAlchemySyncRepositoryService, SQLAlchemySyncRepository),
    ],
)
def test_service_model_type_binding_explicit_subclass_and_unbound_repo(
    service_base: type[Any],
    repo_base: type[Any],
) -> None:
    """Explicit model_type=, subclass re-binding, and inherited unbound repository_type work for async and sync."""
    from sqlalchemy import Integer, String
    from sqlalchemy.orm import DeclarativeBase, mapped_column

    class _Base(DeclarativeBase):
        pass

    class _ModelA(_Base):
        __tablename__ = "svc_model_a"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    class _ModelB(_Base):
        __tablename__ = "svc_model_b"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    class _BaseService(service_base[_ModelA]):  # type: ignore[misc,valid-type]
        pass

    class _SubService(_BaseService, service_base[_ModelB]):  # type: ignore[misc,valid-type]
        pass

    assert cast("Any", _SubService).repository_type.model_type is _ModelB

    session: Any = (
        AsyncMock(spec=AsyncSession, bind=MagicMock(), info={})
        if service_base is SQLAlchemyAsyncRepositoryService
        else MagicMock(spec=Session, bind=MagicMock(), info={})
    )
    svc_override = cast("Any", _BaseService)(session=session, model_type=_ModelB)
    assert svc_override.repository.model_type is _ModelB

    class _CustomGenericRepo(repo_base):  # type: ignore[misc,valid-type]
        custom_flag = True

    class _ParentWithUnboundRepo(service_base[_ModelA]):  # type: ignore[misc,valid-type]
        repository_type = _CustomGenericRepo

    class _ChildWithInheritedRepo(_ParentWithUnboundRepo):
        pass

    assert _ChildWithInheritedRepo.repository_type is _CustomGenericRepo


class _DataclassSchemaBase(DeclarativeBase):
    pass


class _DataclassSchemaBook(_DataclassSchemaBase):
    __tablename__ = "to_schema_dataclass_book"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    pages: Mapped[int]


@dataclass(frozen=True)
class _BookRead:
    id: int
    title: str
    label: str = field(default="book", init=False)


@dataclass
class _BookSummary:
    title: str
    edition: Optional[int] = None


_DATACLASS_VALIDATED: list[str] = []


@pytest.fixture
def dataclass_schema_session() -> Iterator[Session]:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://")
    _DataclassSchemaBase.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(_DataclassSchemaBook(id=i, title=f"book {i}", pages=i * 100) for i in range(1, 6))
        db.commit()
        yield db
    engine.dispose()


@pytest.fixture(params=[True, False], ids=["msgspec", "no-msgspec"])
def dataclass_msgspec_installed(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    monkeypatch.setattr("advanced_alchemy.service._util.MSGSPEC_INSTALLED", request.param)
    return bool(request.param)


def _schema_books(session: Session) -> list[_DataclassSchemaBook]:
    from sqlalchemy import select

    return list(session.scalars(select(_DataclassSchemaBook).order_by(_DataclassSchemaBook.id)))


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_dataclass_single_item(dataclass_schema_session: Session) -> None:
    from advanced_alchemy.service import ResultConverter

    book = _schema_books(dataclass_schema_session)[0]
    converted = ResultConverter().to_schema(book, schema_type=_BookRead)

    assert converted == _BookRead(id=1, title="book 1")
    assert converted.label == "book"


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_dataclass_offset_page(dataclass_schema_session: Session) -> None:
    from advanced_alchemy.filters import LimitOffsetFilter
    from advanced_alchemy.service import OffsetPagination, ResultConverter

    rows = _schema_books(dataclass_schema_session)[1:3]
    page = ResultConverter().to_schema(rows, 5, filters=[LimitOffsetFilter(limit=2, offset=1)], schema_type=_BookRead)

    assert isinstance(page, OffsetPagination)
    assert page.items == [_BookRead(id=2, title="book 2"), _BookRead(id=3, title="book 3")]
    assert (page.limit, page.offset, page.total) == (2, 1, 5)


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_dataclass_cursor_page(dataclass_schema_session: Session) -> None:
    from sqlalchemy import select

    from advanced_alchemy.filters import CursorFilter
    from advanced_alchemy.service import CursorPagination, ResultConverter

    cursor_filter = CursorFilter([("id", "asc")], 2)
    rows = list(
        dataclass_schema_session.scalars(
            cursor_filter.append_to_statement(select(_DataclassSchemaBook), _DataclassSchemaBook)
        )
    )

    page = ResultConverter().to_schema(rows, filters=[cursor_filter], schema_type=_BookRead, pagination_type="cursor")

    assert isinstance(page, CursorPagination)
    assert page.items == [_BookRead(id=1, title="book 1"), _BookRead(id=2, title="book 2")]
    assert page.has_next is True


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_dataclass_rows_mappings_and_dicts(dataclass_schema_session: Session) -> None:
    from sqlalchemy import select

    from advanced_alchemy.service import ResultConverter

    rows: list[Any] = list(
        dataclass_schema_session.execute(
            select(_DataclassSchemaBook.id, _DataclassSchemaBook.title).where(_DataclassSchemaBook.id == 4)
        ).all()
    )
    mapping = (
        dataclass_schema_session.execute(
            select(_DataclassSchemaBook.id, _DataclassSchemaBook.title).where(_DataclassSchemaBook.id == 5)
        )
        .mappings()
        .one()
    )
    converter = ResultConverter()

    assert converter.to_schema(rows, schema_type=_BookRead).items == [_BookRead(id=4, title="book 4")]
    assert converter.to_schema(mapping, schema_type=_BookRead) == _BookRead(id=5, title="book 5")
    assert converter.to_schema({"id": 6, "title": "book 6", "pages": 600}, schema_type=_BookRead) == _BookRead(
        id=6, title="book 6"
    )


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_dataclass_missing_optional_field_uses_default(dataclass_schema_session: Session) -> None:
    from advanced_alchemy.service import ResultConverter

    book = _schema_books(dataclass_schema_session)[0]
    assert ResultConverter().to_schema(book, schema_type=_BookSummary) == _BookSummary(title="book 1")


def test_to_schema_dataclass_expired_attributes_load_without_msgspec(
    dataclass_schema_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from advanced_alchemy.service import ResultConverter

    monkeypatch.setattr("advanced_alchemy.service._util.MSGSPEC_INSTALLED", False)
    book = _schema_books(dataclass_schema_session)[0]
    dataclass_schema_session.expire(book)

    assert ResultConverter().to_schema(book, schema_type=_BookRead) == _BookRead(id=1, title="book 1")


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_pydantic_dataclass_runs_validators(dataclass_schema_session: Session) -> None:
    from pydantic import field_validator
    from pydantic.dataclasses import dataclass as pydantic_dataclass

    from advanced_alchemy.service import ResultConverter

    @pydantic_dataclass
    class _BookValidated:
        id: int
        title: str

        @field_validator("title")
        @classmethod
        def shout(cls, value: str) -> str:
            _DATACLASS_VALIDATED.append(value)
            return value.upper()

    rows = _schema_books(dataclass_schema_session)[:2]
    converter = ResultConverter()
    _DATACLASS_VALIDATED.clear()

    single = converter.to_schema(rows[0], schema_type=_BookValidated)
    page = converter.to_schema(rows, schema_type=_BookValidated)

    assert single == _BookValidated(id=1, title="BOOK 1")
    assert page.items == [_BookValidated(id=1, title="BOOK 1"), _BookValidated(id=2, title="BOOK 2")]
    assert _DATACLASS_VALIDATED[:3] == ["book 1", "book 1", "book 2"]


def test_to_schema_unsupported_schema_type_is_rejected(dataclass_schema_session: Session) -> None:
    from advanced_alchemy.exceptions import AdvancedAlchemyError
    from advanced_alchemy.service import ResultConverter

    class _NotASchema:
        pass

    book = _schema_books(dataclass_schema_session)[0]
    schema_type: Any = _NotASchema

    with pytest.raises(AdvancedAlchemyError, match="dataclass"):
        ResultConverter().to_schema(book, schema_type=schema_type)


def test_pydantic_dataclass_to_schema_nested_orm_from_attributes() -> None:
    """Pydantic dataclass to_schema validates nested ORM objects via from_attributes=True."""
    from pydantic import BaseModel
    from pydantic.dataclasses import dataclass as pydantic_dataclass
    from pydantic.dataclasses import rebuild_dataclass

    from advanced_alchemy.service import ResultConverter

    class NestedChild(BaseModel):
        label: str

    @pydantic_dataclass
    class ParentSchema:
        id: int
        child: NestedChild

    rebuild_dataclass(cast("Any", ParentSchema), _types_namespace={"NestedChild": NestedChild})

    class _OrmChild:
        def __init__(self, label: str) -> None:
            self.label = label

    class _OrmParent:
        def __init__(self, id_: int, child: _OrmChild) -> None:
            self.id = id_
            self.child = child

    converter = ResultConverter()
    parent_one: Any = _OrmParent(1, _OrmChild("a"))
    parent_list: Any = [_OrmParent(1, _OrmChild("a")), _OrmParent(2, _OrmChild("b"))]
    single = converter.to_schema(parent_one, schema_type=ParentSchema)
    assert single == ParentSchema(id=1, child=NestedChild(label="a"))

    page = converter.to_schema(parent_list, schema_type=ParentSchema)
    assert page.items == [
        ParentSchema(id=1, child=NestedChild(label="a")),
        ParentSchema(id=2, child=NestedChild(label="b")),
    ]


async def test_service_accepts_repository_protocols_and_mock_overrides() -> None:
    """Services parameterized by repository protocols support concrete and mock implementations."""

    class CustomAsyncRepoProtocol(SQLAlchemyAsyncRepositoryProtocol[MockModel], Protocol):
        async def get_by_name(self, name: str) -> Optional[MockModel]: ...

    class CustomSyncRepoProtocol(SQLAlchemySyncRepositoryProtocol[MockModel], Protocol):
        def get_by_name(self, name: str) -> Optional[MockModel]: ...

    class RealAsyncRepo(SQLAlchemyAsyncRepository[MockModel]):
        model_type = MockModel

        async def get_by_name(self, name: str) -> Optional[MockModel]:
            return await self.get_one_or_none(name=name)

    class FakeAsyncRepo(SQLAlchemyAsyncMockRepository[MockModel]):
        model_type = MockModel

        async def get_by_name(self, name: str) -> Optional[MockModel]:
            return await self.get_one_or_none(name=name)

    class RealSyncRepo(SQLAlchemySyncRepository[MockModel]):
        model_type = MockModel

        def get_by_name(self, name: str) -> Optional[MockModel]:
            return self.get_one_or_none(name=name)

    class FakeSyncRepo(SQLAlchemySyncMockRepository[MockModel]):
        model_type = MockModel

        def get_by_name(self, name: str) -> Optional[MockModel]:
            return self.get_one_or_none(name=name)

    class ProtocolAsyncService(SQLAlchemyAsyncRepositoryService[MockModel, CustomAsyncRepoProtocol]):
        repository_type: type[CustomAsyncRepoProtocol] = RealAsyncRepo

        async def find_by_name(self, name: str) -> Optional[MockModel]:
            return await self.repository.get_by_name(name)

    class FakeAsyncService(ProtocolAsyncService):
        repository_type = FakeAsyncRepo

    class ProtocolSyncService(SQLAlchemySyncRepositoryService[MockModel, CustomSyncRepoProtocol]):
        repository_type: type[CustomSyncRepoProtocol] = RealSyncRepo

        def find_by_name(self, name: str) -> Optional[MockModel]:
            return self.repository.get_by_name(name)

    class FakeSyncService(ProtocolSyncService):
        repository_type = FakeSyncRepo

    class BuiltinAsyncProtocolService(
        SQLAlchemyAsyncRepositoryService[MockModel, SQLAlchemyAsyncRepositoryProtocol[MockModel]]
    ):
        pass

    class BuiltinSyncProtocolService(
        SQLAlchemySyncRepositoryService[MockModel, SQLAlchemySyncRepositoryProtocol[MockModel]]
    ):
        pass

    class SlugAsyncRepo(SQLAlchemyAsyncSlugRepository[MockModel]):
        model_type = MockModel

    class FakeSlugAsyncRepo(SQLAlchemyAsyncMockSlugRepository[MockModel]):
        model_type = MockModel

    class SlugSyncRepo(SQLAlchemySyncSlugRepository[MockModel]):
        model_type = MockModel

    class FakeSlugSyncRepo(SQLAlchemySyncMockSlugRepository[MockModel]):
        model_type = MockModel

    class SlugAsyncService(
        SQLAlchemyAsyncRepositoryService[MockModel, SQLAlchemyAsyncSlugRepositoryProtocol[MockModel]]
    ):
        repository_type: type[SQLAlchemyAsyncSlugRepositoryProtocol[MockModel]] = SlugAsyncRepo

    class FakeSlugAsyncService(SlugAsyncService):
        repository_type = FakeSlugAsyncRepo

    class SlugSyncService(SQLAlchemySyncRepositoryService[MockModel, SQLAlchemySyncSlugRepositoryProtocol[MockModel]]):
        repository_type: type[SQLAlchemySyncSlugRepositoryProtocol[MockModel]] = SlugSyncRepo

    class FakeSlugSyncService(SlugSyncService):
        repository_type = FakeSlugSyncRepo

    class ProtocolAsyncReadService(SQLAlchemyAsyncRepositoryReadService[MockModel, CustomAsyncRepoProtocol]):
        repository_type: type[CustomAsyncRepoProtocol] = RealAsyncRepo

    class FakeAsyncReadService(ProtocolAsyncReadService):
        repository_type = FakeAsyncRepo

    class ProtocolSyncReadService(SQLAlchemySyncRepositoryReadService[MockModel, CustomSyncRepoProtocol]):
        repository_type: type[CustomSyncRepoProtocol] = RealSyncRepo

    class FakeSyncReadService(ProtocolSyncReadService):
        repository_type = FakeSyncRepo

    async_session = AsyncMock(spec=AsyncSession, bind=MagicMock(), info={})
    sync_session = MagicMock(spec=Session, bind=MagicMock(), info={})

    FakeAsyncRepo.__database_clear__()
    FakeSyncRepo.__database_clear__()
    try:
        real_async_svc = ProtocolAsyncService(session=async_session)
        fake_async_svc = FakeAsyncService(session=async_session)
        override_async_svc = ProtocolAsyncService(session=async_session, repository_type=FakeAsyncRepo)
        assert isinstance(real_async_svc.repository, RealAsyncRepo)
        assert isinstance(fake_async_svc.repository, FakeAsyncRepo)
        assert isinstance(override_async_svc.repository, FakeAsyncRepo)
        assert isinstance(FakeAsyncReadService(session=async_session).repository, FakeAsyncRepo)

        created_async = await fake_async_svc.create(MockModel(name="alice"))
        found_async = await fake_async_svc.find_by_name("alice")
        assert found_async is created_async
        assert (
            await fake_async_svc.repository.get_or_none(created_async.id, uniquify=True, use_cache=False)
            is created_async
        )

        async with ProtocolAsyncService.new(session=async_session, repository_type=FakeAsyncRepo) as new_async_svc:
            assert isinstance(new_async_svc.repository, FakeAsyncRepo)

        real_sync_svc = ProtocolSyncService(session=sync_session)
        fake_sync_svc = FakeSyncService(session=sync_session)
        override_sync_svc = ProtocolSyncService(session=sync_session, repository_type=FakeSyncRepo)
        assert isinstance(real_sync_svc.repository, RealSyncRepo)
        assert isinstance(fake_sync_svc.repository, FakeSyncRepo)
        assert isinstance(override_sync_svc.repository, FakeSyncRepo)
        assert isinstance(FakeSyncReadService(session=sync_session).repository, FakeSyncRepo)

        created_sync = fake_sync_svc.create(MockModel(name="bob"))
        found_sync = fake_sync_svc.find_by_name("bob")
        assert found_sync is created_sync
        assert fake_sync_svc.repository.get_or_none(created_sync.id, uniquify=True, use_cache=False) is created_sync

        with ProtocolSyncService.new(session=sync_session, repository_type=FakeSyncRepo) as new_sync_svc:
            assert isinstance(new_sync_svc.repository, FakeSyncRepo)

        builtin_async_svc = BuiltinAsyncProtocolService(session=async_session)
        builtin_sync_svc = BuiltinSyncProtocolService(session=sync_session)
        assert isinstance(builtin_async_svc.repository, SQLAlchemyAsyncRepository)
        assert isinstance(builtin_sync_svc.repository, SQLAlchemySyncRepository)

        assert isinstance(SlugAsyncService(session=async_session).repository, SlugAsyncRepo)
        assert isinstance(FakeSlugAsyncService(session=async_session).repository, FakeSlugAsyncRepo)
        assert isinstance(SlugSyncService(session=sync_session).repository, SlugSyncRepo)
        assert isinstance(FakeSlugSyncService(session=sync_session).repository, FakeSlugSyncRepo)
    finally:
        FakeAsyncRepo.__database_clear__()
        FakeSyncRepo.__database_clear__()


_GENERIC_SCHEMA_ITEM_T = TypeVar("_GENERIC_SCHEMA_ITEM_T")


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_to_schema_annotated_generic_union_and_typeddict(dataclass_schema_session: Session) -> None:
    """Verify to_schema handles Annotated, generic Structs, PEP 604 unions, and TypedDict rows/models."""
    import msgspec

    class _GenericStruct(msgspec.Struct, Generic[_GENERIC_SCHEMA_ITEM_T]):
        id: _GENERIC_SCHEMA_ITEM_T
        title: str

    class _TaggedBook(msgspec.Struct, Generic[_GENERIC_SCHEMA_ITEM_T], tag="book"):
        id: _GENERIC_SCHEMA_ITEM_T
        title: str

    class _TaggedAlt(msgspec.Struct, tag="alt"):
        code: str

    class _ArrayAlt(msgspec.Struct, array_like=True):
        code: str

    class _BookTypedDict(TypedDict):
        id: int
        title: str

    converter = ResultConverter()
    book = _schema_books(dataclass_schema_session)[0]
    mapping = (
        dataclass_schema_session.execute(
            select(_DataclassSchemaBook.id, _DataclassSchemaBook.title).where(_DataclassSchemaBook.id == 2)
        )
        .mappings()
        .one()
    )

    annotated_result = converter.to_schema(book, schema_type=cast("Any", Annotated[_GenericStruct[int], "meta"]))
    optional_result = converter.to_schema(book, schema_type=cast("Any", Optional[_GenericStruct[int]]))
    mixed_td_union = converter.to_schema(book, schema_type=cast("Any", Union[_BookTypedDict, _ArrayAlt]))
    generic_result = converter.to_schema(book, schema_type=cast("Any", _GenericStruct[int]))
    typeddict_from_model = converter.to_schema(book, schema_type=cast("Any", _BookTypedDict))
    typeddict_from_mapping = converter.to_schema(mapping, schema_type=cast("Any", _BookTypedDict))
    typeddict_page = converter.to_schema([mapping], schema_type=cast("Any", _BookTypedDict))

    assert annotated_result == _GenericStruct(id=1, title="book 1")
    assert optional_result == _GenericStruct(id=1, title="book 1")
    assert mixed_td_union == {"id": 1, "title": "book 1"}
    assert generic_result == _GenericStruct(id=1, title="book 1")
    assert typeddict_from_model == {"id": 1, "title": "book 1"}
    assert typeddict_from_mapping == {"id": 2, "title": "book 2"}
    assert typeddict_page.items == [{"id": 2, "title": "book 2"}]

    if sys.version_info >= (3, 10):
        pep604_optional = converter.to_schema(book, schema_type=cast("Any", _GenericStruct[int] | None))
        pep604_none = converter.to_schema(cast("Any", None), schema_type=cast("Any", _GenericStruct[int] | None))
        pep604_union = converter.to_schema(
            cast("Any", {"type": "book", "id": 1, "title": "book 1"}),
            schema_type=cast("Any", _TaggedBook[int] | _TaggedAlt),
        )
        pep604_td_union = converter.to_schema(book, schema_type=cast("Any", _BookTypedDict | _ArrayAlt))
        assert pep604_optional == _GenericStruct(id=1, title="book 1")
        assert pep604_none is None
        assert pep604_union == _TaggedBook(id=1, title="book 1")
        assert pep604_td_union == {"id": 1, "title": "book 1"}


def test_to_schema_optional_dataclass_and_attrs_preserve_none(dataclass_schema_session: Session) -> None:
    """Verify Optional wrappers on dataclass and attrs targets preserve None instead of stripping the wrapper."""

    @dataclass
    class _PlainBookDC:
        id: int
        title: str

    converter = ResultConverter()
    book = _schema_books(dataclass_schema_session)[0]
    assert converter.to_schema(cast("Any", None), schema_type=cast("Any", Optional[_PlainBookDC])) is None
    if sys.version_info >= (3, 10):
        assert converter.to_schema(cast("Any", None), schema_type=cast("Any", _PlainBookDC | None)) is None
    assert converter.to_schema(book, schema_type=cast("Any", Optional[_PlainBookDC])) == _PlainBookDC(
        id=1, title="book 1"
    )

    if PYDANTIC_INSTALLED:
        from pydantic.dataclasses import dataclass as pydantic_dataclass

        @pydantic_dataclass
        class _PydanticBookDC:
            id: int
            title: str

        assert converter.to_schema(cast("Any", None), schema_type=cast("Any", Optional[_PydanticBookDC])) is None
        assert converter.to_schema(book, schema_type=cast("Any", Optional[_PydanticBookDC])) == _PydanticBookDC(
            id=1, title="book 1"
        )

    if ATTRS_INSTALLED:
        import attrs

        @attrs.define
        class _AttrsBook:
            id: int
            title: str

        assert converter.to_schema(cast("Any", None), schema_type=cast("Any", Optional[_AttrsBook])) is None
        assert converter.to_schema(book, schema_type=cast("Any", Optional[_AttrsBook])) == _AttrsBook(
            id=1, title="book 1"
        )


@pytest.mark.parametrize(
    "bad_type",
    [
        Annotated[object, "meta"],
        Union[object, int],
        *([object | int] if sys.version_info >= (3, 10) else []),
    ],
)
def test_to_schema_non_type_annotations_raise_advanced_alchemy_error(
    dataclass_schema_session: Session,
    bad_type: Any,
) -> None:
    """Verify non-class typing annotations raise AdvancedAlchemyError instead of issubclass TypeError."""
    book = _schema_books(dataclass_schema_session)[0]
    converter = ResultConverter()

    with pytest.raises(AdvancedAlchemyError):
        converter.to_schema(book, schema_type=cast("Any", bad_type))


class _CustomUUID(UUID):
    pass


class _UnsupportedTarget:
    pass


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_to_schema_msgspec_dec_hook_contract() -> None:
    """Verify to_schema converts UUID, Path, and datetime via msgspec and preserves validation/decode errors."""
    import msgspec

    from advanced_alchemy.service._util import DEFAULT_TYPE_DECODERS, _default_msgspec_deserializer

    class _HexUUID:
        def __init__(self, hex_value: str) -> None:
            self.hex = hex_value

    class _RichStruct(msgspec.Struct):
        uid: _CustomUUID
        location: Path
        created: dt.datetime

    class _UnsupportedStruct(msgspec.Struct):
        item: _UnsupportedTarget

    uid_hex = "12345678123456781234567812345678"
    created = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc)
    converter = ResultConverter()
    converted = converter.to_schema(
        cast("Any", {"uid": _HexUUID(uid_hex), "location": "foo/bar", "created": created}),
        schema_type=_RichStruct,
    )
    assert converted == _RichStruct(uid=_CustomUUID(uid_hex), location=Path("foo/bar"), created=created)

    assert len(DEFAULT_TYPE_DECODERS) >= 1
    assert not any(predicate(dt.datetime) for predicate, _ in DEFAULT_TYPE_DECODERS)
    assert not any(predicate(dt.date) for predicate, _ in DEFAULT_TYPE_DECODERS)
    assert not any(predicate(dt.time) for predicate, _ in DEFAULT_TYPE_DECODERS)

    class _IPv4Struct(msgspec.Struct):
        addr: ipaddress.IPv4Address

    assert converter.to_schema(cast("Any", {"addr": "1.2.3.4"}), schema_type=_IPv4Struct) == _IPv4Struct(
        addr=ipaddress.IPv4Address("1.2.3.4")
    )
    with pytest.raises(NotImplementedError):
        _default_msgspec_deserializer(object(), "raw")

    def _raise_validation(_t: Any, _v: Any) -> Any:
        raise ValidationError("bad field")

    def _raise_decode(_t: Any, _v: Any) -> Any:
        raise DecodeError("bad payload")

    with pytest.raises(ValidationError, match="bad field"):
        _default_msgspec_deserializer(_UnsupportedTarget, "x", type_decoders=[(lambda _: True, _raise_validation)])
    with pytest.raises(DecodeError, match="bad payload"):
        _default_msgspec_deserializer(_UnsupportedTarget, "x", type_decoders=[(lambda _: True, _raise_decode)])


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_to_schema_unhashable_annotated_sequence_and_mixed_union(dataclass_schema_session: Session) -> None:
    """Verify unhashable Annotated metadata, inherited TypedDicts, mixed unions, and None elements work."""
    import msgspec

    class _BaseTypedDict(TypedDict):
        id: int

    class _ChildTypedDict(_BaseTypedDict):
        title: str

    class _SummaryStruct(msgspec.Struct, array_like=True):
        code: str

    converter = ResultConverter()
    books = _schema_books(dataclass_schema_session)[:2]
    unhashable_td = Annotated[_ChildTypedDict, ["unhashable"]]

    single = converter.to_schema(books[0], schema_type=cast("Any", unhashable_td))
    page = converter.to_schema(cast("Any", [books[0], None]), schema_type=cast("Any", Optional[_ChildTypedDict]))
    mixed_page = converter.to_schema(
        cast("Any", [books[0], _SummaryStruct(code="custom")]),
        schema_type=cast("Any", Union[_ChildTypedDict, _SummaryStruct]),
    )

    assert single == {"id": 1, "title": "book 1"}
    assert page.items == [{"id": 1, "title": "book 1"}, None]
    assert mixed_page.items == [{"id": 1, "title": "book 1"}, _SummaryStruct(code="custom")]


@pytest.mark.usefixtures("dataclass_msgspec_installed")
def test_to_schema_dataclass_and_attrs_dynamic_flags(
    dataclass_schema_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify to_schema honors dynamic CATTRS_INSTALLED and optional None sequence entries."""
    import advanced_alchemy.service._util as service_util

    converter = ResultConverter()
    books = _schema_books(dataclass_schema_session)[:1]
    if MSGSPEC_INSTALLED:
        monkeypatch.setattr(service_util, "MSGSPEC_INSTALLED", False)
        assert converter.to_schema(books[0], schema_type=_BookRead) == _BookRead(id=1, title="book 1")
        monkeypatch.undo()

    if ATTRS_INSTALLED:
        import attrs

        @attrs.define
        class _DynAttrsBook:
            id: int
            title: str

        monkeypatch.setattr(service_util, "CATTRS_INSTALLED", False)
        page = converter.to_schema(cast("Any", [books[0], None]), schema_type=cast("Any", Optional[_DynAttrsBook]))
        assert page.items == [_DynAttrsBook(id=1, title="book 1"), None]


class _StatusEnum(str, Enum):
    ACTIVE = "active"


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_to_schema_msgspec_temporal_enum_and_uuid_utils() -> None:
    """Verify to_schema converts date/time/datetime/Enum values and uuid_utils.UUID objects."""
    import msgspec

    class _HexHolder:
        def __init__(self, hex_value: str) -> None:
            self.hex = hex_value

    class _TemporalStruct(msgspec.Struct):
        day: dt.date
        moment: dt.time
        created: dt.datetime
        status: _StatusEnum
        uid: UUID
        custom_uid: _CustomUUID

    uid_hex = "abcdef0123456789abcdef0123456789"
    day = dt.date(2026, 2, 3)
    moment = dt.time(4, 5, 6)
    created = dt.datetime(2026, 2, 3, 4, 5, 6, tzinfo=dt.timezone.utc)
    converter = ResultConverter()
    converted = converter.to_schema(
        cast(
            "Any",
            {
                "day": day.isoformat(),
                "moment": moment.isoformat(),
                "created": created.isoformat(),
                "status": "active",
                "uid": uid_hex,
                "custom_uid": _HexHolder(uid_hex),
            },
        ),
        schema_type=_TemporalStruct,
    )
    assert converted == _TemporalStruct(
        day=day,
        moment=moment,
        created=created,
        status=_StatusEnum.ACTIVE,
        uid=UUID(uid_hex),
        custom_uid=_CustomUUID(uid_hex),
    )

    if UUID_UTILS_INSTALLED:

        class _UUIDUtilsStruct(msgspec.Struct):
            raw_uid: UUIDUtils
            from_std: UUIDUtils

        std_uuid = UUID(uid_hex)
        uuid_converted = converter.to_schema(
            cast("Any", {"raw_uid": uid_hex, "from_std": std_uuid}),
            schema_type=_UUIDUtilsStruct,
        )
        assert uuid_converted.raw_uid == UUIDUtils(uid_hex)
        assert uuid_converted.from_std == UUIDUtils(uid_hex)


class _TDRowItem(TypedDict):
    id: int
    title: str


@dataclass
class _DCRowItem:
    id: int
    title: str


def _make_sample_rows() -> tuple[Any, list[Any]]:
    """Create a real SQLAlchemy single ``Row`` and multi-row ``Sequence[Row]``."""
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    metadata = MetaData()
    table = Table(
        "row_schema_items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("title", String(100), nullable=False),
    )
    metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            conn.execute(table.insert(), [{"id": 1, "title": "first"}, {"id": 2, "title": "second"}])
            single_row = conn.execute(select(table.c.id, table.c.title).where(table.c.id == 1)).one()
            all_rows = list(conn.execute(select(table.c.id, table.c.title).order_by(table.c.id)).all())
        return single_row, all_rows
    finally:
        engine.dispose()


def test_to_schema_single_row_without_schema_type_and_cursor_guard() -> None:
    """Verify a single SQLAlchemy ``Row`` is not paginated as a sequence of column values."""
    single_row, all_rows = _make_sample_rows()
    converter = ResultConverter()

    assert converter.to_schema(single_row) is single_row

    page = converter.to_schema(all_rows, total=2)
    assert isinstance(page, OffsetPagination)
    assert list(page.items) == all_rows
    assert page.total == 2

    cursor_filter = CursorFilter(keys=[("id", "asc")], limit=1)
    assert converter.to_schema(single_row, filters=[cursor_filter]) is single_row
    with pytest.raises(ImproperConfigurationError, match="requires a sequence of rows"):
        converter.to_schema(single_row, filters=[cursor_filter], pagination_type="cursor")


@pytest.mark.parametrize(
    "backend_kind",
    [
        "dataclass_with_msgspec",
        "dataclass_without_msgspec",
        pytest.param("typeddict", marks=pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")),
        pytest.param("msgspec", marks=pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")),
        pytest.param("pydantic", marks=pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="pydantic not installed")),
        pytest.param(
            "pydantic_dataclass",
            marks=pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="pydantic not installed"),
        ),
        pytest.param("attrs_cattrs", marks=pytest.mark.skipif(not ATTRS_INSTALLED, reason="attrs not installed")),
        pytest.param("attrs_plain", marks=pytest.mark.skipif(not ATTRS_INSTALLED, reason="attrs not installed")),
    ],
)
def test_to_schema_converts_single_row_and_row_sequence(
    backend_kind: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify single ``Row`` and ``Sequence[Row]`` convert across every supported schema backend."""
    single_row, all_rows = _make_sample_rows()
    converter = ResultConverter()

    schema_type: Any
    expected_one: Any
    expected_two: Any

    if backend_kind == "dataclass_with_msgspec":
        schema_type = _DCRowItem
        expected_one = _DCRowItem(id=1, title="first")
        expected_two = _DCRowItem(id=2, title="second")
    elif backend_kind == "dataclass_without_msgspec":
        monkeypatch.setattr(service_util, "MSGSPEC_INSTALLED", False)
        schema_type = _DCRowItem
        expected_one = _DCRowItem(id=1, title="first")
        expected_two = _DCRowItem(id=2, title="second")
    elif backend_kind == "typeddict":
        schema_type = _TDRowItem
        expected_one = {"id": 1, "title": "first"}
        expected_two = {"id": 2, "title": "second"}
    elif backend_kind == "msgspec":
        import msgspec

        class _StructRowItem(msgspec.Struct):
            id: int
            title: str

        schema_type = _StructRowItem
        expected_one = _StructRowItem(id=1, title="first")
        expected_two = _StructRowItem(id=2, title="second")
    elif backend_kind == "pydantic":
        from pydantic import BaseModel

        class _PydanticRowItem(BaseModel):
            id: int
            title: str

        schema_type = _PydanticRowItem
        expected_one = _PydanticRowItem(id=1, title="first")
        expected_two = _PydanticRowItem(id=2, title="second")
    elif backend_kind == "pydantic_dataclass":
        from pydantic.dataclasses import dataclass as pydantic_dataclass

        @pydantic_dataclass
        class _PydanticDCRowItem:
            id: int
            title: str

        schema_type = _PydanticDCRowItem
        expected_one = _PydanticDCRowItem(id=1, title="first")
        expected_two = _PydanticDCRowItem(id=2, title="second")
    else:
        import attrs

        if backend_kind == "attrs_plain":
            monkeypatch.setattr(service_util, "CATTRS_INSTALLED", False)

        @attrs.define
        class _AttrsRowItem:
            id: int
            title: str

        schema_type = _AttrsRowItem
        expected_one = _AttrsRowItem(id=1, title="first")
        expected_two = _AttrsRowItem(id=2, title="second")

    assert converter.to_schema(single_row, schema_type=schema_type) == expected_one
    assert converter.to_schema(single_row._mapping, schema_type=schema_type) == expected_one

    page = converter.to_schema(all_rows, total=2, schema_type=schema_type)
    assert isinstance(page, OffsetPagination)
    assert list(page.items) == [expected_one, expected_two]
    assert page.total == 2


class _TDBook(TypedDict):
    title: str


class _TDProfile(TypedDict):
    bio: str


class _TDAuthor(TypedDict):
    name: str
    books: list[_TDBook]
    profile: Optional[_TDProfile]


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_to_schema_nested_typeddict_from_orm_relationships_and_overloads() -> None:
    """Verify nested TypedDict fields convert from ORM relationships and Optional/Annotated targets work without cast."""
    import msgspec
    from sqlalchemy import ForeignKey
    from sqlalchemy.orm import relationship

    from advanced_alchemy.service._util import ResultConverter

    class _Base(DeclarativeBase):
        pass

    class _Profile(_Base):
        __tablename__ = "td_rel_profile"
        id: Mapped[int] = mapped_column(primary_key=True)
        bio: Mapped[str] = mapped_column(String(100))

    class _Author(_Base):
        __tablename__ = "td_rel_author"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(100))
        profile_id: Mapped[Optional[int]] = mapped_column(ForeignKey("td_rel_profile.id"), nullable=True)
        profile: Mapped[Optional[_Profile]] = relationship()
        books: Mapped[list[_Book]] = relationship(back_populates="author")

    class _Book(_Base):
        __tablename__ = "td_rel_book"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(100))
        author_id: Mapped[int] = mapped_column(ForeignKey("td_rel_author.id"))
        author: Mapped[_Author] = relationship(back_populates="books")

    class _SimpleStruct(msgspec.Struct):
        name: str

    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    _Base.metadata.create_all(engine)
    converter = ResultConverter()
    try:
        with Session(engine) as session:
            author = _Author(
                name="Ada",
                profile=_Profile(bio="Mathematician"),
                books=[_Book(title="Notes"), _Book(title="Engine")],
            )
            solo = _Author(name="Grace", profile=None, books=[])
            session.add_all([author, solo])
            session.commit()
            session.refresh(author)
            session.refresh(solo)

            converted = converter.to_schema(author, schema_type=_TDAuthor)
            assert converted == {
                "name": "Ada",
                "profile": {"bio": "Mathematician"},
                "books": [{"title": "Notes"}, {"title": "Engine"}],
            }
            converted_solo = converter.to_schema(solo, schema_type=_TDAuthor)
            assert converted_solo == {"name": "Grace", "profile": None, "books": []}

            opt_target: Any = Optional[_SimpleStruct]
            assert converter.to_schema(None, schema_type=opt_target) is None
            assert converter.to_schema({"name": "Ada"}, schema_type=Optional[_SimpleStruct]) == _SimpleStruct(
                name="Ada"
            )
            assert converter.to_schema({"name": "Ada"}, schema_type=Annotated[_SimpleStruct, "meta"]) == _SimpleStruct(
                name="Ada"
            )
            page = converter.to_schema(
                [{"name": "Ada"}, None],
                total=2,
                schema_type=Optional[_SimpleStruct],
            )
            assert page.items == [_SimpleStruct(name="Ada"), None]
    finally:
        _Base.registry.dispose()
        engine.dispose()

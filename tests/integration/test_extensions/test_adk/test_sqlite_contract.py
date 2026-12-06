import sys
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import Table
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

if sys.version_info < (3, 10):
    pytest.skip("google-adk v2 requires Python 3.10+", allow_module_level=True)

from advanced_alchemy.extensions.adk import (
    ADKAppStateModelMixin,
    ADKArtifactModelMixin,
    ADKAsyncSessionService,
    ADKEventModelMixin,
    ADKMemoryModelMixin,
    ADKSessionModelConfig,
    ADKSessionModelMixin,
    ADKUserStateModelMixin,
    StaleSessionError,
)
from advanced_alchemy.extensions.adk.memory import ADKAsyncMemoryService

pytestmark = [
    pytest.mark.integration,
]


class ContractADKSession(ADKSessionModelMixin):
    __tablename__ = "it_adk_sessions"


class ContractADKEvent(ADKEventModelMixin):
    __tablename__ = "it_adk_events"


class ContractADKAppState(ADKAppStateModelMixin):
    __tablename__ = "it_adk_app_states"


class ContractADKUserState(ADKUserStateModelMixin):
    __tablename__ = "it_adk_user_states"


class ContractADKArtifact(ADKArtifactModelMixin):
    __tablename__ = "it_adk_artifacts"


class ContractADKMemory(ADKMemoryModelMixin):
    __tablename__ = "it_adk_memory_entries"


CONTRACT_MODEL_CONFIG = ADKSessionModelConfig(
    session_model=ContractADKSession,
    event_model=ContractADKEvent,
    app_state_model=ContractADKAppState,
    user_state_model=ContractADKUserState,
    artifact_model=ContractADKArtifact,
)
CONTRACT_TABLES: list[Table] = [
    ContractADKSession.__table__,  # type: ignore[list-item]
    ContractADKEvent.__table__,  # type: ignore[list-item]
    ContractADKAppState.__table__,  # type: ignore[list-item]
    ContractADKUserState.__table__,  # type: ignore[list-item]
    ContractADKArtifact.__table__,  # type: ignore[list-item]
    ContractADKMemory.__table__,  # type: ignore[list-item]
]


@pytest.fixture
async def adk_contract_env(
    async_engine: AsyncEngine,
) -> AsyncIterator[tuple[async_sessionmaker[AsyncSession], ADKSessionModelConfig, type[ADKMemoryModelMixin]]]:
    if getattr(async_engine.dialect, "name", "") in {"mock", "spanner+spanner"}:
        pytest.skip("ADK integration contract requires a live SQL dialect")

    metadata = ContractADKSession.metadata
    async with async_engine.begin() as connection:
        await connection.run_sync(lambda sync_conn: metadata.create_all(sync_conn, tables=CONTRACT_TABLES))
    try:
        yield async_sessionmaker(async_engine, expire_on_commit=False), CONTRACT_MODEL_CONFIG, ContractADKMemory
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(lambda sync_conn: metadata.drop_all(sync_conn, tables=CONTRACT_TABLES))


class TestADKContract:
    async def test_session_service_contract(
        self,
        adk_contract_env: tuple[async_sessionmaker[AsyncSession], ADKSessionModelConfig, type[ADKMemoryModelMixin]],
    ) -> None:
        from google.adk.events.event import Event
        from google.adk.events.event_actions import EventActions

        session_factory, model_config, _ = adk_contract_env
        async with session_factory() as db_session:
            service = ADKAsyncSessionService(db_session, model_config=model_config)
            first = await service.create_session(app_name="app", user_id="user", session_id="session")
            second = await service.get_session(app_name="app", user_id="user", session_id="session")
            assert second is not None

            await service.append_event(
                first,
                Event(
                    id="event-1",
                    invocation_id="invocation-1",
                    author="agent",
                    timestamp=123.5,
                    actions=EventActions(state_delta={"turn": 1}),
                ),
            )

            loaded = await service.get_session(app_name="app", user_id="user", session_id="session")
            assert loaded is not None
            assert loaded.state["turn"] == 1
            assert [event.id for event in loaded.events] == ["event-1"]

            with pytest.raises(StaleSessionError):
                await service.append_event(
                    second,
                    Event(
                        id="event-2",
                        invocation_id="invocation-2",
                        author="agent",
                        timestamp=124.5,
                        actions=EventActions(state_delta={"turn": 2}),
                    ),
                )

    async def test_memory_service_contract(
        self,
        adk_contract_env: tuple[async_sessionmaker[AsyncSession], ADKSessionModelConfig, type[ADKMemoryModelMixin]],
    ) -> None:
        from google.adk.events.event import Event
        from google.genai import types

        session_factory, _, memory_model = adk_contract_env
        async with session_factory() as db_session:
            service = ADKAsyncMemoryService(db_session, memory_model=memory_model)
            await service.add_events_to_memory(
                app_name="app",
                user_id="user",
                session_id="session",
                events=[
                    Event(
                        id="event-1",
                        invocation_id="invocation",
                        author="agent",
                        timestamp=123.5,
                        content=types.Content(parts=[types.Part(text="billing plan changed")]),
                    ),
                ],
            )

            results: Any = await service.search_memory(app_name="app", user_id="user", query="billing")

            assert [memory.id for memory in results.memories] == ["event-1"]

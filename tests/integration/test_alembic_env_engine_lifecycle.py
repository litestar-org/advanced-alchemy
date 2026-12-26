from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from advanced_alchemy.alembic.commands import AlembicCommands
from advanced_alchemy.config import AlembicAsyncConfig, AlembicSyncConfig, SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from alembic import command


def test_sync_env_preserves_caller_supplied_in_memory_engine(tmp_path: Path) -> None:
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    original_pool = engine.pool
    config = SQLAlchemySyncConfig(
        engine_instance=engine,
        alembic_config=AlembicSyncConfig(
            script_config=str(tmp_path / "alembic.ini"),
            script_location=str(tmp_path / "migrations"),
        ),
    )
    commands = AlembicCommands(sqlalchemy_config=config)
    commands.init(directory=str(tmp_path / "migrations"))
    commands.upgrade()

    assert engine.pool is original_pool
    with engine.connect() as conn:
        tables = inspect(conn).get_table_names()
        assert "alembic_versions" in tables
    engine.dispose()


def test_async_env_preserves_caller_supplied_in_memory_engine(tmp_path: Path) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    original_pool = engine.pool
    config = SQLAlchemyAsyncConfig(
        engine_instance=engine,
        alembic_config=AlembicAsyncConfig(
            script_config=str(tmp_path / "alembic.ini"),
            script_location=str(tmp_path / "migrations"),
        ),
    )
    commands = AlembicCommands(sqlalchemy_config=config)
    commands.init(directory=str(tmp_path / "migrations"))
    commands.upgrade()

    assert engine.pool is original_pool

    async def _check() -> list[str]:
        async with engine.connect() as conn:
            tables = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
        await engine.dispose()
        return tables

    assert "alembic_versions" in asyncio.run(_check())


def test_sync_env_supports_shared_connection_attribute(tmp_path: Path) -> None:
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    config = SQLAlchemySyncConfig(
        engine_instance=engine,
        alembic_config=AlembicSyncConfig(
            script_config=str(tmp_path / "alembic.ini"),
            script_location=str(tmp_path / "migrations"),
        ),
    )
    commands = AlembicCommands(sqlalchemy_config=config)
    commands.init(directory=str(tmp_path / "migrations"))

    alembic_cfg = commands._get_alembic_command_config()
    with engine.connect() as conn:
        alembic_cfg.attributes["connection"] = conn
        command.upgrade(alembic_cfg, "head")
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_versions'"))
        assert result.scalar() == "alembic_versions"
    engine.dispose()


@pytest.mark.asyncio
async def test_async_env_supports_shared_connection_attribute_in_running_loop(tmp_path: Path) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    config = SQLAlchemyAsyncConfig(
        engine_instance=engine,
        alembic_config=AlembicAsyncConfig(
            script_config=str(tmp_path / "alembic.ini"),
            script_location=str(tmp_path / "migrations"),
        ),
    )
    commands = AlembicCommands(sqlalchemy_config=config)
    commands.init(directory=str(tmp_path / "migrations"))

    alembic_cfg = commands._get_alembic_command_config()

    def _run_upgrade(sync_conn: object) -> None:
        alembic_cfg.attributes["connection"] = sync_conn
        command.upgrade(alembic_cfg, "head")

    async with engine.connect() as conn:
        await conn.run_sync(_run_upgrade)
        tables = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
        assert "alembic_versions" in tables
    await engine.dispose()

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from advanced_alchemy.alembic.commands import AlembicCommands
from advanced_alchemy.config import AlembicSyncConfig, SQLAlchemySyncConfig


@pytest.mark.parametrize("template", ["sync", "asyncio"])
def test_script_mako_template_does_not_wrap_in_autocommit_block(template: str) -> None:
    template_path = (
        Path(__file__).resolve().parents[2]
        / "advanced_alchemy"
        / "alembic"
        / "templates"
        / template
        / "script.py.mako"
    )
    content = template_path.read_text(encoding="utf-8")
    assert "autocommit_block" not in content


def test_failed_data_upgrade_rolls_back_atomically(tmp_path: Path) -> None:
    db_path = tmp_path / "rollback.sqlite"
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)"))

    config = SQLAlchemySyncConfig(
        engine_instance=engine,
        alembic_config=AlembicSyncConfig(
            script_config=str(tmp_path / "alembic.ini"),
            script_location=str(tmp_path / "migrations"),
        ),
    )
    commands = AlembicCommands(sqlalchemy_config=config)
    commands.init(directory=str(tmp_path / "migrations"))
    commands.revision(message="insert_then_fail", autogenerate=False)

    versions_dir = tmp_path / "migrations" / "versions"
    revision_file = next(versions_dir.glob("*.py"))
    original = revision_file.read_text(encoding="utf-8")
    updated = original.replace(
        'def data_upgrades() -> None:\n    """Add any optional data upgrade migrations here!"""',
        (
            'def data_upgrades() -> None:\n'
            '    """Add any optional data upgrade migrations here!"""\n'
            '    op.execute(sa.text("INSERT INTO items (id, name) VALUES (1, \'committed\')"))\n'
            '    raise RuntimeError("boom")'
        ),
    )
    assert updated != original
    revision_file.write_text(updated, encoding="utf-8")

    with pytest.raises(RuntimeError, match="boom"):
        commands.upgrade()

    with engine.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM items")).scalar_one()
        assert count == 0
    engine.dispose()

import copy
import dataclasses
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from advanced_alchemy.config import (
    AlembicAsyncConfig,
    EngineConfig,
    RoutingConfig,
    SQLAlchemyAsyncConfig,
    SQLAlchemySyncConfig,
)
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.utils.dataclass import simple_asdict


@pytest.fixture(autouse=True)
def _clear_advanced_alchemy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear ambient ADVANCED_ALCHEMY_* environment variables for test isolation."""
    for key in list(os.environ):
        if key.startswith("ADVANCED_ALCHEMY_"):
            monkeypatch.delenv(key, raising=False)


def test_plain_constructor_ignores_ambient_pyproject_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify plain config construction never loads untrusted pyproject.toml or ambient env vars."""
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.advanced-alchemy]
connection_string = "sqlite+aiosqlite:///untrusted.db"
create_all = true

[tool.advanced-alchemy.alembic_config]
script_location = "/tmp/attacker_migrations"
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADVANCED_ALCHEMY_CONNECTION_STRING", "sqlite+aiosqlite:///env.db")
    monkeypatch.setenv("ADVANCED_ALCHEMY_CREATE_ALL", "true")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_LOCATION", "/tmp/env_migrations")

    config = SQLAlchemyAsyncConfig()
    assert config.connection_string is None
    assert config.create_all is False
    assert config.alembic_config.script_location == "migrations"


def test_defaults_without_env_or_pyproject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify default values are preserved when no env vars or pyproject.toml exist."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()

    config = SQLAlchemyAsyncConfig.from_pyproject()
    assert config.connection_string is None
    assert config.bind_key is None
    assert config.create_all is False
    assert config.enable_touch_updated_timestamp_listener is True
    assert config.enable_file_object_listener is True
    assert config.file_object_raise_on_error is True
    assert config.alembic_config.script_location == "migrations"
    assert config.alembic_config.version_table_name == "alembic_versions"


@pytest.mark.parametrize("table_name", ["advanced-alchemy", "advanced_alchemy", "alchemy"])
def test_pyproject_config_resolution_and_parent_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    table_name: str,
) -> None:
    """Verify [tool.advanced-alchemy] (and aliases) resolution including parent traversal."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        f"""
[tool.{table_name}]
config = "myapp.config:alchemy_config"
connection_string = "sqlite+aiosqlite:///pyproject.db"
bind_key = "primary"
create_all = true
enable_touch_updated_timestamp_listener = false
enable_file_object_listener = false
file_object_raise_on_error = false
pagination_cursor_ttl = 120.5
pagination_cursor_encrypted = true

[tool.{table_name}.engine_config]
echo = "debug"
pool_size = 15
max_overflow = 5
pool_pre_ping = true

[tool.{table_name}.alembic_config]
script_location = "db/migrations"
version_table_name = "custom_alembic_versions"
compare_type = true
""".strip(),
        encoding="utf-8",
    )
    nested = tmp_path / "src" / "app"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    config = SQLAlchemyAsyncConfig.from_pyproject()
    assert config.connection_string == "sqlite+aiosqlite:///pyproject.db"
    assert config.bind_key == "primary"
    assert config.create_all is True
    assert config.enable_touch_updated_timestamp_listener is False
    assert config.enable_file_object_listener is False
    assert config.file_object_raise_on_error is False
    assert config.pagination_cursor_ttl == 120.5
    assert config.pagination_cursor_encrypted is True
    assert config.engine_config.echo == "debug"
    assert config.engine_config.pool_size == 15
    assert config.engine_config.max_overflow == 5
    assert config.engine_config.pool_pre_ping is True
    assert config.alembic_config.script_location == "db/migrations"
    assert config.alembic_config.version_table_name == "custom_alembic_versions"
    assert config.alembic_config.compare_type is True


def test_priority_constructor_over_env_over_pyproject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify priority chain: constructor args > env vars > pyproject.toml > defaults."""
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.advanced-alchemy]
connection_string = "sqlite:///toml.db"
bind_key = "toml_bind"
create_all = true

[tool.advanced-alchemy.engine]
echo = false
pool_size = 5
pool_recycle = 300

[tool.advanced-alchemy.alembic]
script_location = "toml_migrations"
version_table_name = "toml_versions"
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADVANCED_ALCHEMY_CONNECTION_STRING", "sqlite:///env.db")
    monkeypatch.setenv("ADVANCED_ALCHEMY_BIND_KEY", "env_bind")
    monkeypatch.setenv("ADVANCED_ALCHEMY_CREATE_ALL", "true")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ECHO", "true")
    monkeypatch.setenv("ADVANCED_ALCHEMY_POOL_SIZE", "20")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_LOCATION", "env_migrations")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_VERSION_TABLE_NAME", "env_versions")

    from_env = SQLAlchemySyncConfig.from_pyproject()
    assert from_env.connection_string == "sqlite:///env.db"
    assert from_env.bind_key == "env_bind"
    assert from_env.create_all is True
    assert from_env.engine_config.echo is True
    assert from_env.engine_config.pool_size == 20
    assert from_env.engine_config.pool_recycle == 300
    assert from_env.alembic_config.script_location == "env_migrations"
    assert from_env.alembic_config.version_table_name == "env_versions"

    pyproject_only = SQLAlchemySyncConfig.from_pyproject(tmp_path / "pyproject.toml", include_env=False)
    assert pyproject_only.connection_string == "sqlite:///toml.db"
    assert pyproject_only.bind_key == "toml_bind"
    assert pyproject_only.engine_config.pool_size == 5
    assert pyproject_only.alembic_config.script_location == "toml_migrations"

    env_only = SQLAlchemySyncConfig.from_env()
    assert env_only.connection_string == "sqlite:///env.db"
    assert env_only.engine_config.pool_size == 20
    assert env_only.engine_config.pool_recycle != 300

    explicit = SQLAlchemyAsyncConfig.from_pyproject(
        connection_string="sqlite+aiosqlite:///explicit.db",
        create_all=False,
        engine_config=EngineConfig(echo=False),
        alembic_config=AlembicAsyncConfig(script_location="explicit_migrations"),
    )
    assert explicit.connection_string == "sqlite+aiosqlite:///explicit.db"
    assert explicit.bind_key == "env_bind"
    assert explicit.create_all is False
    assert explicit.engine_config.echo is False
    assert explicit.engine_config.pool_size == 20
    assert explicit.engine_config.pool_recycle == 300
    assert explicit.alembic_config.script_location == "explicit_migrations"
    assert explicit.alembic_config.version_table_name == "env_versions"


def test_shared_alembic_config_preserves_explicit_fields_across_configs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reusing one AlembicAsyncConfig across two configs does not lose explicit fields."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_LOCATION", "env_migrations")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_VERSION_TABLE_NAME", "env_versions")

    shared_alembic = AlembicAsyncConfig(script_location="custom_migrations")
    c1 = SQLAlchemyAsyncConfig.from_env(connection_string="sqlite+aiosqlite:///one.db", alembic_config=shared_alembic)
    c2 = SQLAlchemyAsyncConfig.from_env(connection_string="sqlite+aiosqlite:///two.db", alembic_config=shared_alembic)

    assert c1.alembic_config.script_location == "custom_migrations"
    assert c2.alembic_config.script_location == "custom_migrations"
    assert c1.alembic_config.version_table_name == "env_versions"
    assert c2.alembic_config.version_table_name == "env_versions"
    assert "_explicit_fields" not in simple_asdict(shared_alembic)
    assert "_explicit_fields" not in repr(shared_alembic)
    assert "_explicit_fields" not in copy.copy(c1).__dict__


def test_empty_env_vars_fall_through_and_cursor_secret_stays_redacted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty env strings are ignored and pagination_cursor_secret is redacted and not eagerly copied from env."""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.advanced-alchemy]\nconnection_string = "sqlite:///fallback.db"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADVANCED_ALCHEMY_CONNECTION_STRING", "")
    monkeypatch.setenv("ADVANCED_ALCHEMY_PAGINATION_CURSOR_SECRET", "env-cursor-secret")

    cfg = SQLAlchemySyncConfig.from_pyproject()
    assert cfg.connection_string == "sqlite:///fallback.db"
    assert cfg.pagination_cursor_secret is None

    explicit_secret_cfg = SQLAlchemySyncConfig(
        connection_string="sqlite:///:memory:",
        pagination_cursor_secret="super-cursor-secret",
    )
    assert "super-cursor-secret" not in repr(explicit_secret_cfg)


def test_engine_instance_and_routing_config_do_not_conflict_with_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify env connection_string is skipped when engine_instance or routing_config is provided."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("ADVANCED_ALCHEMY_CONNECTION_STRING", "sqlite:///env.db")

    engine = create_engine("sqlite:///:memory:")
    try:
        config_with_engine = SQLAlchemySyncConfig.from_env(engine_instance=engine)
        assert config_with_engine.engine_instance is engine
        assert config_with_engine.connection_string is None
    finally:
        engine.dispose()

    routing = RoutingConfig(engines={"default": ["sqlite+aiosqlite:///primary.db"]})
    config_with_routing = SQLAlchemyAsyncConfig.from_env(routing_config=routing)
    assert config_with_routing.connection_string == "sqlite+aiosqlite:///primary.db"


def test_invalid_toml_raises_improper_configuration_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify malformed pyproject.toml raises ImproperConfigurationError."""
    (tmp_path / "pyproject.toml").write_text("[tool.advanced-alchemy\nbroken = true", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ImproperConfigurationError, match="Failed to parse"):
        SQLAlchemyAsyncConfig.from_pyproject()


@pytest.mark.parametrize(
    ("env_var", "value"),
    [
        ("ADVANCED_ALCHEMY_CREATE_ALL", "maybe"),
        ("ADVANCED_ALCHEMY_POOL_SIZE", "not-an-int"),
        ("ADVANCED_ALCHEMY_PAGINATION_CURSOR_TTL", "not-a-float"),
        ("ADVANCED_ALCHEMY_PAGINATION_CURSOR_TTL", "nan"),
        ("ADVANCED_ALCHEMY_PAGINATION_CURSOR_TTL", "inf"),
        ("ADVANCED_ALCHEMY_PAGINATION_CURSOR_TTL", "-5"),
        ("ADVANCED_ALCHEMY_PAGINATION_CURSOR_TTL", "0"),
        ("ADVANCED_ALCHEMY_ECHO", "verbose"),
    ],
)
def test_invalid_env_values_raise_improper_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env_var: str,
    value: str,
) -> None:
    """Verify invalid environment variable values raise ImproperConfigurationError."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv(env_var, value)

    with pytest.raises(ImproperConfigurationError):
        SQLAlchemyAsyncConfig.from_env()


def test_invalid_pyproject_value_types_raise_improper_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify invalid value types in pyproject.toml raise ImproperConfigurationError."""
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.advanced-alchemy.engine_config]
pool_size = true
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ImproperConfigurationError, match="Invalid integer value"):
        SQLAlchemyAsyncConfig.from_pyproject()


def test_from_pyproject_missing_tomli_raises_missing_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify missing tomli raises MissingDependencyError when reading pyproject.toml."""
    from advanced_alchemy.config import common as config_common
    from advanced_alchemy.exceptions import MissingDependencyError

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.advanced-alchemy]\ncreate_all = true\n", encoding="utf-8")

    def _raise_import_error(_path: Path) -> dict[str, object]:
        msg = "No module named 'tomli'"
        raise ModuleNotFoundError(msg)

    monkeypatch.setattr(config_common, "_load_toml_file", _raise_import_error)
    with pytest.raises(MissingDependencyError, match="tomli"):
        SQLAlchemyAsyncConfig.from_pyproject(pyproject)


def test_alembic_config_explicit_fields_invisible_to_dataclass_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify tracked explicit fields stay hidden from dataclass helpers and survive shallow copies."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_SCRIPT_LOCATION", "env_migrations")
    monkeypatch.setenv("ADVANCED_ALCHEMY_ALEMBIC_VERSION_TABLE_NAME", "env_versions")

    cfg = AlembicAsyncConfig(script_location="custom_migrations")
    copied = copy.copy(cfg)

    assert [f.name for f in dataclasses.fields(cfg)] == [f.name for f in dataclasses.fields(AlembicAsyncConfig)]
    assert "_explicit_fields" not in dataclasses.asdict(cfg)
    assert "_explicit_fields" not in simple_asdict(cfg)
    assert "_explicit_fields" not in repr(cfg)
    assert cfg == AlembicAsyncConfig(script_location="custom_migrations")

    resolved = SQLAlchemyAsyncConfig.from_env(connection_string="sqlite+aiosqlite:///:memory:", alembic_config=copied)
    assert resolved.alembic_config.script_location == "custom_migrations"
    assert resolved.alembic_config.version_table_name == "env_versions"

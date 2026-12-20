"""Unit tests for the encrypted column types and their optional-dependency facade."""

import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Union

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, column, literal, select
from sqlalchemy.dialects import sqlite
from sqlalchemy.sql.cache_key import NO_CACHE

from advanced_alchemy.config import SQLAlchemyAsyncConfig, SQLAlchemySyncConfig
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.types import (
    DEFAULT_ENCRYPTION_KEY_ENV,
    EncryptedString,
    EncryptedText,
    get_default_encryption_key,
    set_default_encryption_key,
)


@pytest.fixture(autouse=True)
def _clear_encryption_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEFAULT_ENCRYPTION_KEY_ENV, raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)


def test_cryptography_installed_flag_is_bool() -> None:
    from advanced_alchemy.typing import CRYPTOGRAPHY_INSTALLED

    assert isinstance(CRYPTOGRAPHY_INSTALLED, bool)


def test_fernet_backend_requires_cryptography(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types import encrypted_string

    monkeypatch.setattr(encrypted_string, "CRYPTOGRAPHY_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        encrypted_string.FernetBackend()


def test_encrypted_string_definition_without_key_does_not_warn(recwarn: pytest.WarningsRecorder) -> None:
    EncryptedString()
    EncryptedText()
    assert not [w for w in recwarn.list if issubclass(w.category, DeprecationWarning)]


def test_encrypted_string_default_key_warns_on_mount() -> None:
    enc = EncryptedString()
    with pytest.warns(DeprecationWarning, match="key"):
        enc.mount_vault()


def test_encrypted_text_default_key_warns_on_mount() -> None:
    enc = EncryptedText()
    with pytest.warns(DeprecationWarning, match="key"):
        enc.mount_vault()


def test_encrypted_string_explicit_key_no_warning(recwarn: pytest.WarningsRecorder) -> None:
    enc = EncryptedString(key="explicit-key")
    enc.mount_vault()
    assert not [w for w in recwarn.list if issubclass(w.category, DeprecationWarning)]


def test_subclass_repr_renders_own_name_without_leaking_key() -> None:
    """EncryptedText and EncryptedString must omit key from repr and preserve class name."""

    def secret_provider() -> str:
        return "super-secret"

    enc_text = EncryptedText(key="super-secret")
    enc_str = EncryptedString(key="super-secret")
    enc_callable = EncryptedString(key=secret_provider)

    assert repr(enc_text) == "EncryptedText(backend=FernetBackend, length=None)"
    assert repr(enc_str) == "EncryptedString(backend=FernetBackend, length=None)"
    assert repr(enc_callable) == "EncryptedString(backend=FernetBackend, length=None)"
    assert "super-secret" not in repr(enc_text)
    assert "super-secret" not in repr(enc_str)
    assert "secret_provider" not in repr(enc_callable)


def test_repr_includes_custom_key_env() -> None:
    enc_str = EncryptedString(key="super-secret", key_env="CUSTOM_ENC_KEY")
    enc_text = EncryptedText(key="super-secret", length=64, key_env="CUSTOM_ENC_KEY")

    assert repr(enc_str) == "EncryptedString(backend=FernetBackend, length=None, key_env='CUSTOM_ENC_KEY')"
    assert repr(enc_text) == "EncryptedText(backend=FernetBackend, length=64, key_env='CUSTOM_ENC_KEY')"


def test_lazy_key_resolution_precedence(monkeypatch: pytest.MonkeyPatch, recwarn: pytest.WarningsRecorder) -> None:
    dialect = sqlite.dialect()
    monkeypatch.setenv(DEFAULT_ENCRYPTION_KEY_ENV, "env-key")

    enc_env = EncryptedString()
    token_env = enc_env.process_bind_param("hello", dialect)
    assert token_env is not None
    assert EncryptedString(key="env-key").process_result_value(token_env, dialect) == "hello"

    monkeypatch.setenv("CUSTOM_KEY_ENV", "custom-env-key")
    enc_custom_env = EncryptedString(key_env="CUSTOM_KEY_ENV")
    token_custom = enc_custom_env.process_bind_param("world", dialect)
    assert token_custom is not None
    assert EncryptedString(key="custom-env-key").process_result_value(token_custom, dialect) == "world"

    set_default_encryption_key("default-key")
    assert get_default_encryption_key() == "default-key"
    enc_default = EncryptedString()
    token_default = enc_default.process_bind_param("from-default", dialect)
    assert token_default is not None
    assert EncryptedString(key="default-key").process_result_value(token_default, dialect) == "from-default"

    enc_explicit = EncryptedString(key="explicit-key")
    token_explicit = enc_explicit.process_bind_param("from-explicit", dialect)
    assert token_explicit is not None
    assert EncryptedString(key="explicit-key").process_result_value(token_explicit, dialect) == "from-explicit"

    assert not [w for w in recwarn.list if issubclass(w.category, DeprecationWarning)]


@pytest.mark.parametrize("bad_key", ["", b"", lambda: "", lambda: b""])
def test_empty_explicit_key_raises_without_fallback(
    monkeypatch: pytest.MonkeyPatch,
    bad_key: "Union[str, bytes, object]",
) -> None:
    monkeypatch.setenv(DEFAULT_ENCRYPTION_KEY_ENV, "env-fallback")
    set_default_encryption_key("default-fallback")
    enc = EncryptedString(key=bad_key)  # type: ignore[arg-type]
    with pytest.raises(ImproperConfigurationError, match="empty"):
        enc.mount_vault()


@pytest.mark.parametrize("bad_default", ["", b"", lambda: "", lambda: b""])
def test_empty_default_key_raises_without_env_fallback(
    monkeypatch: pytest.MonkeyPatch,
    bad_default: "Union[str, bytes, object]",
) -> None:
    monkeypatch.setenv(DEFAULT_ENCRYPTION_KEY_ENV, "env-fallback")
    set_default_encryption_key(bad_default)  # type: ignore[arg-type]
    enc = EncryptedString()
    with pytest.raises(ImproperConfigurationError, match="empty"):
        enc.mount_vault()


def test_config_encryption_key_is_engine_scoped_and_redacts_repr() -> None:
    async_config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        encryption_key="async-config-secret",
    )
    assert get_default_encryption_key() is None
    assert "async-config-secret" not in repr(async_config)

    async_engine = async_config.get_engine()
    sync_config = SQLAlchemySyncConfig(
        connection_string="sqlite:///:memory:",
        encryption_key=b"sync-config-secret",
    )
    sync_engine = sync_config.get_engine()
    assert "sync-config-secret" not in repr(sync_config)

    try:
        enc = EncryptedString()
        async_token = enc.process_bind_param("async-payload", async_engine.sync_engine.dialect)
        sync_token = enc.process_bind_param("sync-payload", sync_engine.dialect)
        assert async_token is not None
        assert sync_token is not None
        assert (
            EncryptedString(key="async-config-secret").process_result_value(
                async_token, async_engine.sync_engine.dialect
            )
            == "async-payload"
        )
        assert (
            EncryptedString(key=b"sync-config-secret").process_result_value(sync_token, sync_engine.dialect)
            == "sync-payload"
        )
    finally:
        sync_engine.dispose()


def test_config_repr_redacts_connection_string_passwords() -> None:
    from advanced_alchemy.config import RoutingConfig
    from advanced_alchemy.config.routing import EngineConfig as RoutingEngineConfig

    cfg = SQLAlchemyAsyncConfig(
        connection_string="postgresql+asyncpg://appuser:topsecretpw@db-host:5432/appdb",
        pagination_cursor_secret="cursor-topsecret",
    )
    rendered = repr(cfg)
    assert "topsecretpw" not in rendered
    assert "cursor-topsecret" not in rendered
    assert "postgresql+asyncpg://appuser:***@db-host:5432/appdb" in rendered

    routing = RoutingConfig(
        engines={
            "default": [RoutingEngineConfig(connection_string="postgresql://u:pw_primary@primary/db")],
            "read": ["postgresql://u:pw_replica@replica/db"],
        }
    )
    routing_cfg = SQLAlchemySyncConfig(routing_config=routing)
    rendered_routing = repr(routing_cfg)
    assert "pw_primary" not in rendered_routing
    assert "pw_replica" not in rendered_routing
    assert "primary/db" in rendered_routing
    assert "replica/db" in rendered_routing


def test_empty_or_missing_env_var_raises_without_random_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DEFAULT_ENCRYPTION_KEY_ENV, "")
    monkeypatch.setenv("SECRET_KEY", "fallback-must-not-be-used")
    with pytest.raises(ImproperConfigurationError, match=DEFAULT_ENCRYPTION_KEY_ENV):
        EncryptedString().mount_vault()

    monkeypatch.delenv("CUSTOM_MISSING_ENC_KEY", raising=False)
    with pytest.raises(ImproperConfigurationError, match="CUSTOM_MISSING_ENC_KEY"):
        EncryptedString(key_env="CUSTOM_MISSING_ENC_KEY").mount_vault()

    monkeypatch.setenv("CUSTOM_MISSING_ENC_KEY", "")
    with pytest.raises(ImproperConfigurationError, match="CUSTOM_MISSING_ENC_KEY"):
        EncryptedString(key_env="CUSTOM_MISSING_ENC_KEY").mount_vault()


def test_secret_key_env_fallback_and_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    dialect = sqlite.dialect()
    monkeypatch.setenv("SECRET_KEY", "app-secret-fallback")
    enc_fallback = EncryptedString()
    token = enc_fallback.process_bind_param("payload", dialect)
    assert token is not None
    expected_derived = hmac.new(
        b"app-secret-fallback", b"advanced-alchemy-encrypted-string-enc-v1", hashlib.sha256
    ).digest()
    assert EncryptedString(key=expected_derived).process_result_value(token, dialect) == "payload"
    with pytest.raises(Exception):
        EncryptedString(key="app-secret-fallback").process_result_value(token, dialect)

    monkeypatch.setenv(DEFAULT_ENCRYPTION_KEY_ENV, "primary-enc-key")
    enc_primary = EncryptedString()
    token_primary = enc_primary.process_bind_param("payload-2", dialect)
    assert token_primary is not None
    assert EncryptedString(key="primary-enc-key").process_result_value(token_primary, dialect) == "payload-2"

    monkeypatch.delenv(DEFAULT_ENCRYPTION_KEY_ENV, raising=False)
    monkeypatch.setenv("SECRET_KEY", "")
    with pytest.warns(DeprecationWarning, match="key"):
        EncryptedString().mount_vault()


def test_pgcrypto_resolves_passphrase_per_execution_and_engine() -> None:
    """PGCryptoBackend resolves per-engine and rotating keys on every execution even when SQL is cached."""
    import base64

    from sqlalchemy.dialects import postgresql

    from advanced_alchemy.types.encrypted_string import PGCryptoBackend

    current = {"key": "pg-key-1"}
    enc = EncryptedString(key=lambda: current["key"], backend=PGCryptoBackend)
    metadata = MetaData()
    tbl = Table("pg_items", metadata, Column("id", Integer, primary_key=True), Column("secret", enc))

    pg_dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    stmt = tbl.insert().values(id=1, secret="hello")
    compiled = stmt.compile(dialect=pg_dialect)
    params_1 = compiled.construct_params()
    key_param_names = [name for name in params_1 if name.startswith("aa_pgcrypto_key")]
    assert len(key_param_names) == 1
    param_name = key_param_names[0]
    param_type = compiled.binds[param_name].type
    assert param_type.process_bind_param(params_1[param_name], pg_dialect) == base64.urlsafe_b64encode(
        b"pg-key-1"
    ).decode("ascii")

    current["key"] = "pg-key-2"
    assert param_type.process_bind_param(params_1[param_name], pg_dialect) == base64.urlsafe_b64encode(
        b"pg-key-2"
    ).decode("ascii")

    enc_engine = EncryptedString(backend=PGCryptoBackend)
    tbl_multi = Table("pg_multi", metadata, Column("id", Integer, primary_key=True), Column("secret", enc_engine))
    cfg_a = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", encryption_key="engine-a-key")
    cfg_b = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", encryption_key="engine-b-key")
    eng_a = cfg_a.get_engine()
    eng_b = cfg_b.get_engine()
    try:
        sel_compiled = select(tbl_multi.c.secret).compile(dialect=pg_dialect)
        sel_key_name = next(name for name in sel_compiled.binds if name.startswith("aa_pgcrypto_key"))
        sel_param_type = sel_compiled.binds[sel_key_name].type
        assert sel_param_type.process_bind_param(None, eng_a.dialect) == base64.urlsafe_b64encode(
            b"engine-a-key"
        ).decode("ascii")
        assert sel_param_type.process_bind_param(None, eng_b.dialect) == base64.urlsafe_b64encode(
            b"engine-b-key"
        ).decode("ascii")
    finally:
        eng_a.dispose()
        eng_b.dispose()


def test_fernet_backend_is_client_side() -> None:
    """Fernet encrypts in Python, so it advertises no SQL-side expression."""
    from advanced_alchemy.types.encrypted_string import FernetBackend

    backend = FernetBackend()
    backend.mount_vault("k")
    assert backend.bind_expression("v") is None
    assert backend.column_expression("c") is None


def test_pgcrypto_backend_wraps_sql() -> None:
    """PGCrypto runs server-side, wrapping binds/reads in pgcrypto functions."""
    import advanced_alchemy.types as aa_types
    from advanced_alchemy.types import PGCryptoBackend

    assert "PGCryptoBackend" in aa_types.__all__

    backend = PGCryptoBackend()
    backend.mount_vault("k")
    bind_expr = backend.bind_expression(literal("secret"))
    column_expr = backend.column_expression(column("c"))
    assert bind_expr is not None
    assert column_expr is not None
    bind_sql = str(bind_expr)
    column_sql = str(column_expr)
    assert "pgp_sym_encrypt" in bind_sql
    assert "armor" in bind_sql
    assert "pgp_sym_decrypt" in column_sql
    assert "dearmor" in column_sql


def test_pgcrypto_different_keys_distinct_cache_key() -> None:
    """Columns with different keys must not collide in the statement cache."""
    from advanced_alchemy.types.encrypted_string import PGCryptoBackend

    a = EncryptedString(key="key-a", backend=PGCryptoBackend)
    b = EncryptedString(key="key-b", backend=PGCryptoBackend)
    assert a._static_cache_key != b._static_cache_key


def test_custom_key_env_distinct_cache_key() -> None:
    a = EncryptedString(key_env="KEY_A")
    b = EncryptedString(key_env="KEY_B")
    assert a._static_cache_key != b._static_cache_key


def test_fernet_ciphertext_backward_compat() -> None:
    """A token written by an earlier release must still decrypt with the same key.

    Locks the SHA256 key derivation and Fernet format so future changes cannot
    silently render existing rows undecryptable.
    """
    golden_token = "gAAAAABqHELupN0FK6NTQxUQD-7kN1TOxrgP9pVU_NaaW31Y7wljqqG16DHn9ZXxNb2Jqt2UtMqr-Bcjegh84-E6VHkDq1F-Ic8TXqTn2q_i4u-vv_0qEl8="
    enc = EncryptedString(key="golden-key")
    enc.mount_vault()
    assert enc.backend.decrypt(golden_token) == "golden-plaintext"


def test_static_key_caches_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    enc = EncryptedString(key="static-key")
    calls = {"n": 0}
    original = enc.backend.mount_vault

    def counting(key: "Union[str, bytes]") -> None:
        calls["n"] += 1
        original(key)

    monkeypatch.setattr(enc.backend, "mount_vault", counting)
    enc.mount_vault()
    enc.mount_vault()
    assert calls["n"] == 1


def test_callable_key_caches_same_key_and_remounts_on_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    current = {"key": "rotating-key-1"}
    enc = EncryptedString(key=lambda: current["key"])
    calls = {"n": 0}
    original = enc.backend.mount_vault

    def counting(key: "Union[str, bytes]") -> None:
        calls["n"] += 1
        original(key)

    monkeypatch.setattr(enc.backend, "mount_vault", counting)
    enc.mount_vault()
    enc.mount_vault()
    assert calls["n"] == 1

    current["key"] = "rotating-key-2"
    enc.mount_vault()
    assert calls["n"] == 2


def test_mount_vault_thread_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    enc = EncryptedString(key="concurrent-key")
    calls = {"n": 0}
    original = enc.backend.mount_vault

    def counting(key: "Union[str, bytes]") -> None:
        calls["n"] += 1
        original(key)

    monkeypatch.setattr(enc.backend, "mount_vault", counting)
    dialect = sqlite.dialect()

    def worker(i: int) -> str:
        encrypted = enc.process_bind_param(f"value-{i}", dialect)
        assert encrypted is not None
        decrypted = enc.process_result_value(encrypted, dialect)
        assert decrypted is not None
        return decrypted

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(32)))

    assert calls["n"] == 1
    assert results == [f"value-{i}" for i in range(32)]


def test_pgcrypto_statement_cache_safety_and_custom_backend_opt_out() -> None:
    """Built-in PGCryptoBackend caches parameterized SQL without storing keys; custom server-side backends opt out."""
    import base64

    from sqlalchemy import create_engine, event, insert, update
    from sqlalchemy.pool import StaticPool

    from advanced_alchemy.types.encrypted_string import (
        DEFAULT_ENCRYPTION_KEY_ENV,
        EncryptionBackend,
        PGCryptoBackend,
        _PGCryptoKeyParam,  # pyright: ignore[reportPrivateUsage]
    )

    class CustomServerBackend(EncryptionBackend):
        def mount_vault(self, key: Any) -> None:
            self.key = key

        def init_engine(self, key: Any) -> None:
            self.key = key

        def encrypt(self, value: Any) -> str:
            return str(value)

        def decrypt(self, value: Any) -> str:
            return str(value)

        def bind_expression(self, bindvalue: Any) -> Any:
            return bindvalue

    class SubclassPGCrypto(PGCryptoBackend):
        pass

    lazy_pg = EncryptedString(backend=PGCryptoBackend)
    callable_pg = EncryptedString(key=lambda: "dynamic-key", backend=PGCryptoBackend)
    static_pg = EncryptedString(key="static-secret-pg", backend=PGCryptoBackend)
    static_fernet = EncryptedString(key="static-secret-fernet")
    lazy_fernet = EncryptedString()
    custom_lazy = EncryptedString(backend=CustomServerBackend)
    subclass_lazy = EncryptedString(backend=SubclassPGCrypto)
    detached_pg = EncryptedString(backend=PGCryptoBackend)
    assert isinstance(detached_pg.backend, PGCryptoBackend)
    detached_pg.backend.set_key_resolver(None)

    assert lazy_pg._static_cache_key is not NO_CACHE
    assert callable_pg._static_cache_key is not NO_CACHE
    assert static_pg._static_cache_key is not NO_CACHE
    assert lazy_fernet._static_cache_key is not NO_CACHE
    assert custom_lazy._static_cache_key is NO_CACHE
    assert subclass_lazy._static_cache_key is NO_CACHE
    assert detached_pg._static_cache_key is NO_CACHE
    assert "static-secret-pg" not in repr(static_pg._static_cache_key)
    assert "static-secret-fernet" not in repr(static_fernet._static_cache_key)
    assert f"key_env={DEFAULT_ENCRYPTION_KEY_ENV!r}" in repr(EncryptedString(key_env=DEFAULT_ENCRYPTION_KEY_ENV))

    param_a = _PGCryptoKeyParam(lazy_pg._resolve_pgcrypto_passphrase)  # pyright: ignore[reportPrivateUsage]
    param_b = _PGCryptoKeyParam(callable_pg._resolve_pgcrypto_passphrase)  # pyright: ignore[reportPrivateUsage]
    assert param_a._static_cache_key != param_b._static_cache_key

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _register_pgcrypto_stubs(dbapi_conn: Any, _: Any) -> None:
        dbapi_conn.create_function("pgp_sym_encrypt", 2, lambda val, k: f"ENC[{k}]:{val}")
        dbapi_conn.create_function("armor", 1, lambda val: val)
        dbapi_conn.create_function("dearmor", 1, lambda val: val)
        dbapi_conn.create_function("pgp_sym_decrypt", 2, lambda val, k: f"DEC[{k}]({val})")

    active_key = ["rot-key-1"]
    metadata = MetaData()
    tbl = Table(
        "pgcrypto_cache_test",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("secret", EncryptedString(key=lambda: active_key[0], backend=PGCryptoBackend)),
    )
    metadata.create_all(engine)

    with engine.begin() as conn:
        conn.execute(insert(tbl).values(id=1, secret="alpha"))
        ins_cache_size = len(engine._compiled_cache)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage,reportArgumentType]
        active_key[0] = "rot-key-2"
        conn.execute(insert(tbl).values(id=2, secret="beta"))
        assert len(engine._compiled_cache) == ins_cache_size  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage,reportArgumentType]
        active_key[0] = "rot-key-3"
        conn.execute(update(tbl).where(tbl.c.id == 1).values(secret="gamma"))
        first_rows = conn.execute(select(tbl.c.id, tbl.c.secret).order_by(tbl.c.id)).all()
        sel_cache_size = len(engine._compiled_cache)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage,reportArgumentType]
        active_key[0] = "rot-key-4"
        second_rows = conn.execute(select(tbl.c.id, tbl.c.secret).order_by(tbl.c.id)).all()
        assert len(engine._compiled_cache) == sel_cache_size  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage,reportArgumentType]

    def _b64(value: str) -> str:
        return base64.urlsafe_b64encode(value.encode()).decode("ascii")

    assert [tuple(row) for row in first_rows] == [
        (1, f"DEC[{_b64('rot-key-3')}](ENC[{_b64('rot-key-3')}]:gamma)"),
        (2, f"DEC[{_b64('rot-key-3')}](ENC[{_b64('rot-key-2')}]:beta)"),
    ]
    assert [tuple(row) for row in second_rows] == [
        (1, f"DEC[{_b64('rot-key-4')}](ENC[{_b64('rot-key-3')}]:gamma)"),
        (2, f"DEC[{_b64('rot-key-4')}](ENC[{_b64('rot-key-2')}]:beta)"),
    ]
    for cache_key, compiled in engine._compiled_cache.items():  # type: ignore[union-attr]  # pyright: ignore[reportPrivateUsage,reportOptionalMemberAccess]
        blob = repr(cache_key) + repr(str(compiled)) + repr(compiled.params) + repr(compiled.binds)
        for secret in ("rot-key-1", "rot-key-2", "rot-key-3", "rot-key-4"):
            assert secret not in blob
            assert _b64(secret) not in blob


def test_client_side_compile_does_not_mount_vault(recwarn: pytest.WarningsRecorder) -> None:
    """Compiling queries with FernetBackend must not eagerly resolve keys or warn."""
    metadata = MetaData()
    secrets_table = Table(
        "compile_only_secrets", metadata, Column("id", Integer, primary_key=True), Column("val", EncryptedString())
    )
    stmt = select(secrets_table).where(secrets_table.c.val == "abc")
    compiled = stmt.compile(dialect=sqlite.dialect())

    assert "compile_only_secrets" in str(compiled)
    assert not [w for w in recwarn.list if issubclass(w.category, DeprecationWarning)]


def test_lazy_encrypted_columns_sqlite_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    """EncryptedString and EncryptedText resolve keys lazily during real SQLite persistence."""
    metadata = MetaData()
    secrets_table = Table(
        "lazy_secrets",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("token", EncryptedString()),
        Column("notes", EncryptedText(key_env="CUSTOM_SQLITE_ENC_KEY")),
    )
    monkeypatch.setenv("CUSTOM_SQLITE_ENC_KEY", "custom-env-sqlite-key")
    config = SQLAlchemySyncConfig(
        connection_string="sqlite:///:memory:",
        encryption_key="config-sqlite-key",
    )
    engine = config.get_engine()
    metadata.create_all(engine)

    try:
        with config.get_session() as session:
            session.execute(secrets_table.insert().values(id=1, token="api-secret", notes="private-note"))
            session.commit()

        with config.get_session() as session:
            row = session.execute(select(secrets_table)).one()
            assert row.token == "api-secret"
            assert row.notes == "private-note"

        with engine.connect() as conn:
            raw_row = conn.exec_driver_sql("SELECT token, notes FROM lazy_secrets WHERE id = 1").one()
            assert raw_row[0] != "api-secret"
            assert raw_row[1] != "private-note"
            assert (
                EncryptedString(key="config-sqlite-key").process_result_value(raw_row[0], engine.dialect)
                == "api-secret"
            )
            assert (
                EncryptedText(key="custom-env-sqlite-key").process_result_value(raw_row[1], engine.dialect)
                == "private-note"
            )
    finally:
        engine.dispose()


def test_encrypted_string_subclass_cache_key_semantics() -> None:
    """Subclasses respect cache_ok, warn/NO_CACHE when omitted, and include extra constructor args."""
    from sqlalchemy.exc import SAWarning

    class NoCacheEncryptedString(EncryptedString):
        cache_ok = False

    class ImplicitEncryptedString(EncryptedString):
        pass

    class TaggedEncryptedString(EncryptedString):
        cache_ok = True

        def __init__(self, key: Any = None, tag: str = "default", **kwargs: Any) -> None:
            self.tag = tag
            super().__init__(key=key, **kwargs)

    assert NoCacheEncryptedString(key="super-secret-k")._static_cache_key is NO_CACHE  # pyright: ignore[reportPrivateUsage]
    with pytest.warns(SAWarning):
        assert ImplicitEncryptedString(key="super-secret-k")._static_cache_key is NO_CACHE  # pyright: ignore[reportPrivateUsage]

    tagged_a = TaggedEncryptedString(key="super-secret-k", tag="alpha")
    tagged_b = TaggedEncryptedString(key="super-secret-k", tag="beta")
    key_a = tagged_a._static_cache_key  # pyright: ignore[reportPrivateUsage]
    key_b = tagged_b._static_cache_key  # pyright: ignore[reportPrivateUsage]
    assert key_a is not NO_CACHE
    assert key_a != key_b
    assert "alpha" in repr(key_a)
    assert "super-secret-k" not in repr(key_a)
    assert "_static_cache_key" not in tagged_a.__dict__


def test_encrypted_string_multi_engine_dialect_key_isolation() -> None:
    """Two SQLAlchemy engines with distinct encryption_key values isolate one shared EncryptedString column."""
    from cryptography.fernet import InvalidToken

    metadata = MetaData()
    tbl = Table(
        "multi_engine_secrets",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("secret", EncryptedString()),
    )
    config_a = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", encryption_key="engine-a-key")
    config_b = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", encryption_key="engine-b-key")
    engine_a = config_a.get_engine()
    engine_b = config_b.get_engine()
    metadata.create_all(engine_a)
    metadata.create_all(engine_b)
    try:
        with config_a.get_session() as session_a:
            session_a.execute(tbl.insert().values(id=1, secret="alpha-secret"))
            session_a.commit()
        with config_b.get_session() as session_b:
            session_b.execute(tbl.insert().values(id=1, secret="beta-secret"))
            session_b.commit()

        with config_a.get_session() as session_a, config_b.get_session() as session_b:
            assert session_a.execute(select(tbl.c.secret)).scalar_one() == "alpha-secret"
            assert session_b.execute(select(tbl.c.secret)).scalar_one() == "beta-secret"

        with engine_a.connect() as conn_a:
            raw_a = conn_a.exec_driver_sql("SELECT secret FROM multi_engine_secrets WHERE id = 1").scalar_one()
        with pytest.raises(InvalidToken):
            EncryptedString(key="engine-b-key").process_result_value(raw_a, engine_b.dialect)
    finally:
        engine_a.dispose()
        engine_b.dispose()


def test_encrypted_string_distinct_keys_do_not_collide_or_mutate_dict() -> None:
    """EncryptedString must keep distinct keys separate and never write _static_cache_key into __dict__."""
    from sqlalchemy import create_engine, insert
    from sqlalchemy.pool import StaticPool

    enc_a = EncryptedString(key="secret-key-alpha")
    enc_b = EncryptedString(key="secret-key-beta")

    key_a = enc_a._static_cache_key  # pyright: ignore[reportPrivateUsage]
    key_b = enc_b._static_cache_key  # pyright: ignore[reportPrivateUsage]
    assert key_a is not NO_CACHE
    assert key_b is not NO_CACHE
    assert key_a != key_b
    assert "secret-key-alpha" not in repr(key_a)
    assert "secret-key-beta" not in repr(key_b)
    assert "_static_cache_key" not in enc_a.__dict__
    assert "_static_cache_key" not in enc_b.__dict__

    metadata = MetaData()
    tbl = Table(
        "enc_two_keys",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("col_a", enc_a),
        Column("col_b", enc_b),
    )
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            conn.execute(insert(tbl).values(id=1, col_a="val-a", col_b="val-b"))
            row = conn.execute(select(tbl.c.col_a, tbl.c.col_b)).one()
            assert row == ("val-a", "val-b")
    finally:
        engine.dispose()

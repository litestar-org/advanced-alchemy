"""Unit tests for the TOTPSecret column type and TOTPProvider wrapper."""

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, select
from sqlalchemy.dialects import sqlite

from advanced_alchemy.config import SQLAlchemySyncConfig
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.types import DEFAULT_ENCRYPTION_KEY_ENV, set_default_encryption_key
from advanced_alchemy.typing import PYOTP_INSTALLED


@pytest.fixture(autouse=True)
def _clear_encryption_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEFAULT_ENCRYPTION_KEY_ENV, raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)


def test_pyotp_installed_flag_is_bool() -> None:
    assert isinstance(PYOTP_INSTALLED, bool)


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_generate_and_roundtrip_via_provider() -> None:
    import pyotp

    from advanced_alchemy.types import TOTPProvider, generate_totp_secret

    secret = generate_totp_secret()
    provider = TOTPProvider(secret, digits=6, interval=30, digest=None, issuer="ACME")
    code = pyotp.TOTP(secret).now()
    assert provider.verify(code) is True
    assert provider.verify("000000", valid_window=0) in (True, False)
    assert provider.secret == secret
    uri = provider.provisioning_uri(name="alice@example.com")
    assert uri.startswith("otpauth://totp/")
    assert "issuer=ACME" in uri


def test_generate_totp_secret_requires_pyotp(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types import totp

    monkeypatch.setattr(totp, "PYOTP_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        totp.generate_totp_secret()


def test_totp_secret_requires_pyotp(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types import totp

    monkeypatch.setattr(totp, "PYOTP_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        totp.TOTPSecret(key="k")


def test_totp_provider_requires_pyotp(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types import totp

    monkeypatch.setattr(totp, "PYOTP_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        totp.TOTPProvider("ABCDEFGH")


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_requires_configured_key() -> None:
    """TOTPSecret must raise rather than falling back to the random default key."""
    from advanced_alchemy.types import TOTPSecret

    col = TOTPSecret(issuer="ACME")
    with pytest.raises(ImproperConfigurationError, match="requires an encryption key"):
        col.mount_vault()


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_lazy_key_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    """TOTPSecret supports lazy key resolution via default key or key_env."""
    from advanced_alchemy.types import TOTPSecret, generate_totp_secret

    dialect = sqlite.dialect()
    secret = generate_totp_secret()

    set_default_encryption_key("totp-default-key")
    col = TOTPSecret(issuer="ACME")
    encrypted = col.process_bind_param(secret, dialect)
    assert encrypted is not None
    provider = col.process_result_value(encrypted, dialect)
    assert provider is not None
    assert provider.secret == secret

    set_default_encryption_key(None)
    monkeypatch.setenv("CUSTOM_TOTP_KEY", "totp-env-key")
    col_env = TOTPSecret(key_env="CUSTOM_TOTP_KEY")
    encrypted_env = col_env.process_bind_param(secret, dialect)
    assert encrypted_env is not None
    provider_env = col_env.process_result_value(encrypted_env, dialect)
    assert provider_env is not None
    assert provider_env.secret == secret


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_sqlite_round_trip() -> None:
    """TOTPSecret persists and decrypts via a real SQLite engine using config encryption_key."""
    from advanced_alchemy.types import TOTPSecret, generate_totp_secret

    metadata = MetaData()
    totp_table = Table(
        "lazy_totp",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("seed", TOTPSecret(issuer="ACME")),
    )
    config = SQLAlchemySyncConfig(connection_string="sqlite:///:memory:", encryption_key="totp-sqlite-key")
    engine = config.get_engine()
    metadata.create_all(engine)
    secret = generate_totp_secret()

    try:
        with config.get_session() as session:
            session.execute(totp_table.insert().values(id=1, seed=secret))
            session.commit()

        with config.get_session() as session:
            row = session.execute(select(totp_table)).one()
            assert row.seed is not None
            assert row.seed.secret == secret
            assert row.seed.verify(row.seed.now()) is True
    finally:
        engine.dispose()


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_repr_includes_params_without_leaking_key() -> None:
    """The repr must name TOTPSecret and carry its TOTP params without exposing key."""
    from advanced_alchemy.types import TOTPSecret

    rendered = repr(TOTPSecret(key="super-secret", issuer="ACME", digits=8, interval=60))
    assert rendered == (
        "TOTPSecret(backend=FernetBackend, digits=8, interval=60, digest=None, issuer='ACME', length=None)"
    )
    assert "super-secret" not in rendered

    rendered_custom_env = repr(TOTPSecret(key="super-secret", key_env="MY_TOTP_KEY"))
    assert rendered_custom_env == (
        "TOTPSecret(backend=FernetBackend, digits=6, interval=30, digest=None, issuer=None, length=None, key_env='MY_TOTP_KEY')"
    )


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_distinct_params_distinct_cache_key() -> None:
    from advanced_alchemy.types import TOTPSecret

    base = TOTPSecret(key="secret-k", digits=6, interval=30, issuer="ACME")
    diff_digits = TOTPSecret(key="secret-k", digits=8, interval=30, issuer="ACME")
    diff_interval = TOTPSecret(key="secret-k", digits=6, interval=60, issuer="ACME")
    diff_issuer = TOTPSecret(key="secret-k", digits=6, interval=30, issuer="Other")
    assert base._static_cache_key != diff_digits._static_cache_key
    assert base._static_cache_key != diff_interval._static_cache_key
    assert base._static_cache_key != diff_issuer._static_cache_key
    assert "secret-k" not in repr(base._static_cache_key)
    assert "_static_cache_key" not in base.__dict__


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_repr_keeps_explicit_default_key_env() -> None:
    """Verify explicit key_env matching DEFAULT_ENCRYPTION_KEY_ENV stays in TOTPSecret repr."""
    from advanced_alchemy.types.totp import TOTPSecret

    col = TOTPSecret(key_env=DEFAULT_ENCRYPTION_KEY_ENV)
    assert f"key_env={DEFAULT_ENCRYPTION_KEY_ENV!r}" in repr(col)
    assert "key_env=" not in repr(TOTPSecret())


@pytest.mark.skipif(not PYOTP_INSTALLED, reason="pyotp not installed")
def test_totp_secret_secret_key_fallback_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.types import TOTPSecret

    monkeypatch.setenv("SECRET_KEY", "totp-secret-fallback")
    with pytest.raises(ImproperConfigurationError, match="requires an encryption key"):
        TOTPSecret(issuer="ACME").mount_vault()

    monkeypatch.setenv(DEFAULT_ENCRYPTION_KEY_ENV, "")
    with pytest.raises(ImproperConfigurationError, match=DEFAULT_ENCRYPTION_KEY_ENV):
        TOTPSecret(issuer="ACME").mount_vault()

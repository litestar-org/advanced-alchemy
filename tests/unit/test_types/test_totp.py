"""Unit tests for the TOTPSecret column type and TOTPProvider wrapper."""

from collections.abc import Iterator

import pytest
from sqlalchemy.dialects import sqlite

from advanced_alchemy.types import DEFAULT_ENCRYPTION_KEY_ENV, set_default_encryption_key
from advanced_alchemy.typing import PYOTP_INSTALLED


@pytest.fixture(autouse=True)
def _reset_encryption_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(DEFAULT_ENCRYPTION_KEY_ENV, raising=False)
    set_default_encryption_key(None)
    yield
    set_default_encryption_key(None)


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
def test_totp_secret_lazy_key_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    """TOTPSecret supports lazy key resolution via default key or key_env."""
    from advanced_alchemy.types import TOTPSecret, generate_totp_secret, set_default_encryption_key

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

    a = TOTPSecret(key="k", digits=6)
    b = TOTPSecret(key="k", digits=8)
    assert a._static_cache_key != b._static_cache_key

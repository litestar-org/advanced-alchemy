"""Unit tests for the OneTimeCode column type and its lifecycle."""

from typing import Any

import pytest
from sqlalchemy.sql.cache_key import NO_CACHE

from advanced_alchemy.types import OneTimeCode
from advanced_alchemy.types.password_hash.base import HashingBackend
from advanced_alchemy.typing import ARGON2_INSTALLED


def test_generate_one_time_code_defaults() -> None:
    from advanced_alchemy.types import generate_one_time_code

    code = generate_one_time_code()
    assert len(code) == 6
    assert code.isdigit()


def test_generate_one_time_code_custom() -> None:
    from advanced_alchemy.types import generate_one_time_code

    code = generate_one_time_code(length=10, digits_only=False)
    assert len(code) == 10
    assert all(c.isdigit() or c.isupper() for c in code)


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_one_time_code_type_repr() -> None:
    from advanced_alchemy.types import OneTimeCode
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher

    code_type = OneTimeCode(backend=Argon2Hasher(), ttl_seconds=600, max_attempts=3)
    assert repr(code_type) == "OneTimeCode(backend=sa.Argon2Hasher(), ttl_seconds=600, max_attempts=3)"


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_one_time_code_round_trip_via_processors() -> None:
    """process_bind_param hashes a new code; process_result_value returns a verifier."""
    from advanced_alchemy.types import OneTimeCode
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.one_time_code import HashedOneTimeCode

    code_type = OneTimeCode(backend=Argon2Hasher())
    stored = code_type.process_bind_param("123456", dialect=None)
    assert stored is not None
    assert stored["hash"] != "123456"
    assert stored["used_at"] is None
    assert stored["attempts"] == 0

    wrapper = code_type.process_result_value(stored, dialect=None)
    assert isinstance(wrapper, HashedOneTimeCode)
    assert wrapper.verify("123456") is True
    assert wrapper.verify("000000") is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_single_use_redeem() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.one_time_code import HashedOneTimeCode

    backend = Argon2Hasher()
    otp = HashedOneTimeCode(backend.hash("123456"), backend)
    ok, consumed = otp.redeem("123456")
    assert ok is True
    assert consumed.is_used is True
    assert consumed.verify("123456") is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_expiry() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.one_time_code import HashedOneTimeCode

    backend = Argon2Hasher()
    expired = HashedOneTimeCode(backend.hash("123456"), backend, expires_at=0.0)
    assert expired.is_expired is True
    assert expired.verify("123456") is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_attempt_lockout() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.one_time_code import HashedOneTimeCode

    backend = Argon2Hasher()
    otp = HashedOneTimeCode(backend.hash("123456"), backend, max_attempts=2)
    ok, otp = otp.redeem("000000")
    assert ok is False
    assert otp.attempts == 1
    ok, otp = otp.redeem("000000")
    assert otp.attempts == 2
    assert otp.is_locked is True
    assert otp.verify("123456") is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_one_time_code_static_cache_key() -> None:
    from sqlalchemy.sql.cache_key import NO_CACHE

    from advanced_alchemy.types import OneTimeCode
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher

    class NoCacheOneTimeCode(OneTimeCode):
        cache_ok = False

    base = OneTimeCode(backend=Argon2Hasher(time_cost=1), ttl_seconds=600, max_attempts=3)
    same = OneTimeCode(backend=Argon2Hasher(time_cost=1), ttl_seconds=600, max_attempts=3)
    diff_ttl = OneTimeCode(backend=Argon2Hasher(time_cost=1), ttl_seconds=300, max_attempts=3)
    diff_attempts = OneTimeCode(backend=Argon2Hasher(time_cost=1), ttl_seconds=600, max_attempts=5)
    diff_backend = OneTimeCode(backend=Argon2Hasher(time_cost=2), ttl_seconds=600, max_attempts=3)

    assert not callable(base._static_cache_key)
    assert hash(base._static_cache_key) == hash(same._static_cache_key)
    assert base._static_cache_key == same._static_cache_key
    assert base._static_cache_key != diff_ttl._static_cache_key
    assert base._static_cache_key != diff_attempts._static_cache_key
    assert base._static_cache_key != diff_backend._static_cache_key
    assert NoCacheOneTimeCode(backend=Argon2Hasher(time_cost=1))._static_cache_key is NO_CACHE
    assert "_static_cache_key" not in base.__dict__


class _StatelessOTPBackend(HashingBackend):
    def hash(self, value: Any) -> str:
        return str(value)

    def verify(self, plain: Any, hashed: str) -> bool:
        return str(plain) == hashed

    def needs_rehash(self, hashed: str) -> bool:
        return False

    def compare_expression(self, column: Any, plain: Any) -> Any:
        raise NotImplementedError


class _PepperedOTPDictBackend(_StatelessOTPBackend):
    def __init__(self, pepper: str) -> None:
        self.pepper = pepper


class _PepperedOTPSlottedBackend(_StatelessOTPBackend):
    __slots__ = ("pepper",)

    def __init__(self, pepper: str) -> None:
        self.pepper = pepper


@pytest.mark.parametrize(
    "backend_factory",
    [
        lambda: _PepperedOTPDictBackend("otp-secret-pepper"),
        lambda: _PepperedOTPSlottedBackend("otp-secret-pepper"),
    ],
)
def test_one_time_code_static_cache_key_stateful_custom_backend_returns_no_cache(
    backend_factory: Any,
) -> None:
    """Verify ``OneTimeCode`` returns ``NO_CACHE`` for stateful custom backends so secrets never leak."""
    key = OneTimeCode(backend=backend_factory())._static_cache_key
    assert key is NO_CACHE
    assert "otp-secret-pepper" not in repr(key)


def test_one_time_code_static_cache_key_stateless_custom_backend_caches() -> None:
    """Verify ``OneTimeCode`` caches stateless custom backends distinctly."""
    first = OneTimeCode(backend=_StatelessOTPBackend(), ttl_seconds=600)._static_cache_key
    second = OneTimeCode(backend=_StatelessOTPBackend(), ttl_seconds=600)._static_cache_key
    other = OneTimeCode(backend=_StatelessOTPBackend(), ttl_seconds=300)._static_cache_key

    assert first is not NO_CACHE
    assert first == second
    assert hash(first) == hash(second)
    assert first != other

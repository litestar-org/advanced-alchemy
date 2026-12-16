"""Unit tests for the password-hash backends: facade flags, guards, and rehash-on-verify."""

import pytest

from advanced_alchemy.typing import ARGON2_INSTALLED, BCRYPT_INSTALLED, PASSLIB_INSTALLED, PWDLIB_INSTALLED


def test_password_hash_installed_flags_are_bool() -> None:
    assert isinstance(ARGON2_INSTALLED, bool)
    assert isinstance(BCRYPT_INSTALLED, bool)
    assert isinstance(PASSLIB_INSTALLED, bool)
    assert isinstance(PWDLIB_INSTALLED, bool)


def test_passlib_requires_passlib(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types.password_hash import passlib as passlib_module

    monkeypatch.setattr(passlib_module, "PASSLIB_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        passlib_module.PasslibHasher(context=None)  # type: ignore[arg-type]


def test_pwdlib_requires_pwdlib(monkeypatch: pytest.MonkeyPatch) -> None:
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types.password_hash import pwdlib as pwdlib_module

    monkeypatch.setattr(pwdlib_module, "PWDLIB_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        pwdlib_module.PwdlibHasher(hasher=None)  # type: ignore[arg-type]


def test_argon2_requires_argon2(monkeypatch: pytest.MonkeyPatch) -> None:
    """Importing the module is safe; construction guards on the facade flag."""
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types.password_hash import argon2 as argon2_module

    monkeypatch.setattr(argon2_module, "ARGON2_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        argon2_module.Argon2Hasher()


def test_bcrypt_requires_bcrypt(monkeypatch: pytest.MonkeyPatch) -> None:
    """Importing the module is safe; construction guards on the facade flag."""
    from advanced_alchemy.exceptions import MissingDependencyError
    from advanced_alchemy.types.password_hash import bcrypt as bcrypt_module

    monkeypatch.setattr(bcrypt_module, "BCRYPT_INSTALLED", False)
    with pytest.raises(MissingDependencyError):
        bcrypt_module.BcryptHasher()


@pytest.mark.skipif(not BCRYPT_INSTALLED, reason="bcrypt not installed")
def test_bcrypt_needs_rehash_false_for_current() -> None:
    from advanced_alchemy.types.password_hash.bcrypt import BcryptHasher

    backend = BcryptHasher(rounds=4)
    assert backend.needs_rehash(backend.hash("pw")) is False


@pytest.mark.skipif(not BCRYPT_INSTALLED, reason="bcrypt not installed")
def test_bcrypt_needs_rehash_true_for_different_rounds_or_prefix() -> None:
    from advanced_alchemy.types.password_hash.bcrypt import BcryptHasher

    weak_hash = BcryptHasher(rounds=4, prefix=b"2b").hash("pw")
    assert BcryptHasher(rounds=5, prefix=b"2b").needs_rehash(weak_hash) is True
    assert BcryptHasher(rounds=4, prefix=b"2a").needs_rehash(weak_hash) is True


@pytest.mark.skipif(not BCRYPT_INSTALLED, reason="bcrypt not installed")
def test_bcrypt_needs_rehash_false_for_foreign_hash() -> None:
    from advanced_alchemy.types.password_hash.bcrypt import BcryptHasher

    backend = BcryptHasher(rounds=4)
    assert backend.needs_rehash("not-a-hash") is False
    assert backend.needs_rehash("$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA") is False
    assert backend.needs_rehash("$2b$invalid$saltsaltsaltsaltsalt12hash") is False


@pytest.mark.skipif(not BCRYPT_INSTALLED, reason="bcrypt not installed")
def test_bcrypt_hash_verify_and_update() -> None:
    from advanced_alchemy.types.password_hash.base import HashedPassword, PasswordHash
    from advanced_alchemy.types.password_hash.bcrypt import BcryptHasher

    weak_backend = BcryptHasher(rounds=4)
    hashed = weak_backend.hash("secret-pw")
    assert weak_backend.verify("secret-pw", hashed) is True
    assert weak_backend.verify(b"secret-pw", hashed) is True
    assert weak_backend.verify("wrong-pw", hashed) is False
    assert weak_backend.verify(123, hashed) is False
    assert weak_backend.verify(None, hashed) is False
    assert weak_backend.verify("secret-pw", "not-a-valid-bcrypt-hash") is False

    strong_backend = BcryptHasher(rounds=5)
    hp = HashedPassword(hashed, strong_backend)
    ok, upgraded = hp.verify_and_update("secret-pw")
    assert ok is True
    assert upgraded is not None
    assert upgraded != hashed
    assert strong_backend.verify("secret-pw", upgraded) is True
    assert strong_backend.needs_rehash(upgraded) is False
    assert (
        repr(PasswordHash(backend=strong_backend, length=128)) == "PasswordHash(backend=sa.BcryptHasher(), length=128)"
    )


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_argon2_needs_rehash_false_for_current() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher

    backend = Argon2Hasher()
    assert backend.needs_rehash(backend.hash("pw")) is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_argon2_needs_rehash_true_for_weaker() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher

    weak_hash = Argon2Hasher(time_cost=1).hash("pw")
    assert Argon2Hasher(time_cost=10).needs_rehash(weak_hash) is True


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_argon2_needs_rehash_false_for_foreign_hash() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher

    assert Argon2Hasher().needs_rehash("not-a-hash") is False


@pytest.mark.skipif(not PASSLIB_INSTALLED, reason="passlib not installed")
def test_passlib_needs_rehash() -> None:
    from passlib.context import CryptContext

    from advanced_alchemy.types.password_hash.passlib import PasslibHasher

    weak = PasslibHasher(context=CryptContext(schemes=["sha256_crypt"], sha256_crypt__rounds=1000))
    weak_hash = weak.hash("pw")
    strong = PasslibHasher(context=CryptContext(schemes=["sha256_crypt"], sha256_crypt__rounds=100000))
    assert strong.needs_rehash(weak_hash) is True
    assert weak.needs_rehash(weak_hash) is False
    assert strong.needs_rehash("not-a-hash") is False


@pytest.mark.skipif(not PWDLIB_INSTALLED, reason="pwdlib not installed")
def test_pwdlib_needs_rehash() -> None:
    from pwdlib.hashers.argon2 import Argon2Hasher as PwdlibArgon2Hasher

    from advanced_alchemy.types.password_hash.pwdlib import PwdlibHasher

    weak_hash = PwdlibHasher(hasher=PwdlibArgon2Hasher(time_cost=1)).hash("pw")
    strong = PwdlibHasher(hasher=PwdlibArgon2Hasher(time_cost=10))
    assert strong.needs_rehash(weak_hash) is True
    assert strong.needs_rehash("not-a-hash") is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_password_hash_default_length_is_255() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import PasswordHash

    assert PasswordHash(backend=Argon2Hasher()).length == 255


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_argon2_verify_returns_false_for_foreign_hash() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher

    assert Argon2Hasher().verify("pw", "not-a-valid-hash") is False


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_verify_and_update_wrong_password() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import HashedPassword

    backend = Argon2Hasher()
    hp = HashedPassword(backend.hash("right"), backend)
    assert hp.verify_and_update("wrong") == (False, None)


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_verify_and_update_ok_no_rehash() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import HashedPassword

    backend = Argon2Hasher()
    hp = HashedPassword(backend.hash("pw"), backend)
    ok, new = hp.verify_and_update("pw")
    assert ok is True
    assert new is None


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_verify_and_update_ok_with_rehash() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import HashedPassword

    old_hash = Argon2Hasher(time_cost=1).hash("pw")
    strong = Argon2Hasher(time_cost=10)
    hp = HashedPassword(old_hash, strong)
    ok, new = hp.verify_and_update("pw")
    assert ok is True
    assert new is not None
    assert new != old_hash
    assert strong.verify("pw", new) is True


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_password_hash_no_double_hash_on_hashed_or_upgraded_value() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import HashedPassword, PasswordHash

    weak = Argon2Hasher(time_cost=1)
    strong = Argon2Hasher(time_cost=2)
    pw_type = PasswordHash(backend=strong)

    old_hash = weak.hash("pw")
    hp = HashedPassword(old_hash, strong)
    assert pw_type.process_bind_param(hp, None) == old_hash

    ok, upgraded = hp.verify_and_update("pw")
    assert ok is True
    assert upgraded is not None
    bound = pw_type.process_bind_param(upgraded, None)
    assert bound == upgraded
    assert isinstance(bound, str)
    assert strong.verify("pw", bound) is True


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_password_hash_upgraded_writeback_sqlite_round_trip() -> None:
    """Writing back verify_and_update() hash to a real SQLite table does not double-hash."""
    from typing import Any

    from sqlalchemy import Integer, create_engine, select
    from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import HashedPassword, PasswordHash

    weak = Argon2Hasher(time_cost=1)
    strong = Argon2Hasher(time_cost=2)

    class _Base(DeclarativeBase):
        pass

    class _Account(_Base):
        __tablename__ = "pw_upgrade_roundtrip"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        password: Mapped[Any] = mapped_column(PasswordHash(backend=strong))

    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)

    try:
        with Session(engine) as session:
            session.add(_Account(id=1, password=HashedPassword(weak.hash("pw"), strong)))
            session.commit()

        with Session(engine) as session:
            account = session.execute(select(_Account).where(_Account.id == 1)).scalar_one()
            ok, upgraded = account.password.verify_and_update("pw")
            assert ok is True
            assert upgraded is not None
            account.password = upgraded
            session.commit()

        with Session(engine) as session:
            reloaded = session.execute(select(_Account).where(_Account.id == 1)).scalar_one()
            assert reloaded.password.verify("pw") is True
            assert strong.needs_rehash(reloaded.password.hash_string) is False
    finally:
        engine.dispose()


@pytest.mark.skipif(not BCRYPT_INSTALLED, reason="bcrypt not installed")
def test_password_hash_static_cache_key_bcrypt() -> None:
    from sqlalchemy.sql.cache_key import NO_CACHE

    from advanced_alchemy.types.password_hash.base import PasswordHash
    from advanced_alchemy.types.password_hash.bcrypt import BcryptHasher

    class NoCachePasswordHash(PasswordHash):
        cache_ok = False

    first = PasswordHash(backend=BcryptHasher(rounds=4, prefix=b"2b"), length=128)
    same = PasswordHash(backend=BcryptHasher(rounds=4, prefix=b"2b"), length=128)
    diff_rounds = PasswordHash(backend=BcryptHasher(rounds=5, prefix=b"2b"), length=128)
    diff_length = PasswordHash(backend=BcryptHasher(rounds=4, prefix=b"2b"), length=255)

    assert not callable(first._static_cache_key)
    assert hash(first._static_cache_key) == hash(same._static_cache_key)
    assert first._static_cache_key == same._static_cache_key
    assert first._static_cache_key != diff_rounds._static_cache_key
    assert first._static_cache_key != diff_length._static_cache_key
    assert NoCachePasswordHash(backend=BcryptHasher(rounds=4))._static_cache_key is NO_CACHE
    assert "_static_cache_key" not in first.__dict__


@pytest.mark.skipif(not ARGON2_INSTALLED, reason="argon2-cffi not installed")
def test_password_hash_static_cache_key_argon2() -> None:
    from advanced_alchemy.types.password_hash.argon2 import Argon2Hasher
    from advanced_alchemy.types.password_hash.base import PasswordHash

    weak = PasswordHash(backend=Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1))
    weak_copy = PasswordHash(backend=Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1))
    strong = PasswordHash(backend=Argon2Hasher(time_cost=2, memory_cost=1024, parallelism=1))

    assert hash(weak._static_cache_key) == hash(weak_copy._static_cache_key)
    assert weak._static_cache_key == weak_copy._static_cache_key
    assert weak._static_cache_key != strong._static_cache_key


@pytest.mark.skipif(not PASSLIB_INSTALLED, reason="passlib not installed")
def test_password_hash_static_cache_key_passlib() -> None:
    from passlib.context import CryptContext
    from sqlalchemy.sql.cache_key import NO_CACHE

    from advanced_alchemy.types.password_hash.base import PasswordHash
    from advanced_alchemy.types.password_hash.passlib import PasslibHasher

    weak = PasswordHash(backend=PasslibHasher(CryptContext(schemes=["sha256_crypt"], sha256_crypt__rounds=1000)))
    weak_copy = PasswordHash(backend=PasslibHasher(CryptContext(schemes=["sha256_crypt"], sha256_crypt__rounds=1000)))
    strong = PasswordHash(backend=PasslibHasher(CryptContext(schemes=["sha256_crypt"], sha256_crypt__rounds=10000)))

    assert weak._static_cache_key is not NO_CACHE
    assert strong._static_cache_key is not NO_CACHE
    assert hash(weak._static_cache_key) == hash(weak_copy._static_cache_key)
    assert weak._static_cache_key == weak_copy._static_cache_key
    assert weak._static_cache_key != strong._static_cache_key


@pytest.mark.skipif(not PWDLIB_INSTALLED, reason="pwdlib not installed")
def test_password_hash_static_cache_key_pwdlib() -> None:
    from pwdlib.hashers.argon2 import Argon2Hasher as PwdlibArgon2Hasher
    from sqlalchemy.sql.cache_key import NO_CACHE

    from advanced_alchemy.types.password_hash.base import PasswordHash
    from advanced_alchemy.types.password_hash.pwdlib import PwdlibHasher

    weak = PasswordHash(backend=PwdlibHasher(PwdlibArgon2Hasher(time_cost=1)))
    weak_copy = PasswordHash(backend=PwdlibHasher(PwdlibArgon2Hasher(time_cost=1)))
    strong = PasswordHash(backend=PwdlibHasher(PwdlibArgon2Hasher(time_cost=2)))

    assert weak._static_cache_key is not NO_CACHE
    assert strong._static_cache_key is not NO_CACHE
    assert hash(weak._static_cache_key) == hash(weak_copy._static_cache_key)
    assert weak._static_cache_key == weak_copy._static_cache_key
    assert weak._static_cache_key != strong._static_cache_key

    class _PepperedHasher(PwdlibArgon2Hasher):
        def __init__(self, pepper: str) -> None:
            super().__init__(time_cost=1)
            self.pepper = pepper

    assert PasswordHash(backend=PwdlibHasher(_PepperedHasher("p1")))._static_cache_key is NO_CACHE


def test_password_hash_static_cache_key_custom_mutable_backend_returns_no_cache() -> None:
    from typing import Any

    from sqlalchemy.sql.cache_key import NO_CACHE

    from advanced_alchemy.types.password_hash.base import HashingBackend, PasswordHash

    class MutableBackend(HashingBackend):
        def __init__(self) -> None:
            self.state: dict[str, Any] = {"dynamic": 1}

        def hash(self, value: Any) -> str:
            return str(value)

        def verify(self, plain: Any, hashed: str) -> bool:
            return str(plain) == hashed

        def needs_rehash(self, hashed: str) -> bool:
            return False

        def compare_expression(self, column: Any, plain: Any) -> Any:
            raise NotImplementedError

    class StatelessBackend(HashingBackend):
        def hash(self, value: Any) -> str:
            return str(value)

        def verify(self, plain: Any, hashed: str) -> bool:
            return str(plain) == hashed

        def needs_rehash(self, hashed: str) -> bool:
            return False

        def compare_expression(self, column: Any, plain: Any) -> Any:
            raise NotImplementedError

    assert PasswordHash(backend=MutableBackend())._static_cache_key is NO_CACHE
    assert hash(PasswordHash(backend=StatelessBackend())._static_cache_key) == hash(
        PasswordHash(backend=StatelessBackend())._static_cache_key
    )


def test_password_hash_static_cache_key_slotted_backend_and_subclass_attrs() -> None:
    from typing import Any

    from sqlalchemy.sql.cache_key import NO_CACHE

    from advanced_alchemy.types.password_hash.base import HashingBackend, PasswordHash

    class SlottedBackend(HashingBackend):
        __slots__ = ("rounds",)

        def __init__(self, rounds: int) -> None:
            self.rounds = rounds

        def hash(self, value: Any) -> str:
            return str(value)

        def verify(self, plain: Any, hashed: str) -> bool:
            return str(plain) == hashed

        def needs_rehash(self, hashed: str) -> bool:
            return False

        def compare_expression(self, column: Any, plain: Any) -> Any:
            raise NotImplementedError

    class MutableSlottedBackend:
        __slots__ = ("state",)

        def __init__(self) -> None:
            self.state: dict[str, int] = {"a": 1}

    class CustomPasswordHash(PasswordHash):
        cache_ok = True

        def __init__(self, backend: HashingBackend, tag: str = "default") -> None:
            self.tag = tag
            super().__init__(backend=backend)

    a = PasswordHash(backend=SlottedBackend(4))
    b = PasswordHash(backend=SlottedBackend(8))
    assert a._static_cache_key is not NO_CACHE
    assert a._static_cache_key != b._static_cache_key
    assert PasswordHash(backend=MutableSlottedBackend())._static_cache_key is NO_CACHE  # type: ignore[arg-type]

    sub_a = CustomPasswordHash(SlottedBackend(4), tag="a")
    sub_b = CustomPasswordHash(SlottedBackend(4), tag="b")
    assert sub_a._static_cache_key is not NO_CACHE
    assert sub_a._static_cache_key != sub_b._static_cache_key

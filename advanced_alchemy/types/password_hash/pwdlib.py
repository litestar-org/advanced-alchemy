"""Pwdlib Hashing Backend."""

from typing import TYPE_CHECKING, Any, Union

from sqlalchemy.sql.cache_key import NO_CACHE

from advanced_alchemy.exceptions import MissingDependencyError
from advanced_alchemy.types.password_hash.base import (
    _UNHASHABLE,  # pyright: ignore[reportPrivateUsage]
    HashingBackend,
    _extract_attr_key,  # pyright: ignore[reportPrivateUsage]
    _has_extra_instance_state,  # pyright: ignore[reportPrivateUsage]
)
from advanced_alchemy.typing import PWDLIB_INSTALLED

if TYPE_CHECKING:
    from pwdlib.hashers.base import HasherProtocol
    from sqlalchemy import BinaryExpression, ColumnElement

__all__ = ("PwdlibHasher",)

_PWDLIB_CACHE_ATTRS = (
    "rounds",
    "prefix",
    "time_cost",
    "memory_cost",
    "parallelism",
    "hash_len",
    "salt_len",
    "encoding",
    "type",
)
_PWDLIB_OWN_ATTRS = frozenset({"hasher"})


class PwdlibHasher(HashingBackend):
    """Hashing backend using Pwdlib."""

    def __init__(self, hasher: "HasherProtocol") -> None:
        """Initialize PwdlibBackend.

        Args:
            hasher: The Pwdlib hasher to use for hashing and verification.

        Raises:
            MissingDependencyError: If the ``pwdlib`` package is not installed.
        """
        if not PWDLIB_INSTALLED:
            raise MissingDependencyError(package="pwdlib")
        self.hasher = hasher

    def _cache_key(self) -> Any:
        if type(self) is not PwdlibHasher and _has_extra_instance_state(self, PwdlibHasher, _PWDLIB_OWN_ATTRS):
            return NO_CACHE
        if not type(self.hasher).__module__.startswith("pwdlib.hashers."):
            return NO_CACHE
        inner: Any = getattr(self.hasher, "_hasher", self.hasher)
        items = _extract_attr_key(inner, _PWDLIB_CACHE_ATTRS)
        if items is _UNHASHABLE or not items:
            return NO_CACHE
        return (type(self), type(self.hasher), *items)

    def hash(self, value: "Union[str, bytes]") -> str:
        """Hash the given value using the Pwdlib context.

        Args:
            value: The plain text value to hash. Will be converted to string.

        Returns:
            The hashed string.
        """
        return self.hasher.hash(self._ensure_bytes(value))

    def verify(self, plain: "Union[str, bytes]", hashed: str) -> bool:
        """Verify a plain text value against a hash using the Pwdlib context.

        Args:
            plain: The plain text value to verify. Will be converted to string.
            hashed: The hash to verify against.

        Returns:
            True if the plain text matches the hash, False otherwise.
        """
        try:
            return self.hasher.verify(self._ensure_bytes(plain), hashed)
        except Exception:  # noqa: BLE001
            return False

    def needs_rehash(self, hashed: str) -> bool:
        """Return True if the wrapped hasher reports the stored hash as stale.

        Args:
            hashed: The stored hash string.

        Returns:
            True if the hash should be regenerated; False for an unparsable or foreign hash.
        """
        try:
            return self.hasher.check_needs_rehash(hashed)
        except Exception:  # noqa: BLE001
            return False

    def compare_expression(self, column: "ColumnElement[str]", plain: Any) -> "BinaryExpression[bool]":
        """Direct SQL comparison is not supported for Pwdlib.

        Raises:
            NotImplementedError: Always raised.
        """
        msg = "PwdlibHasher does not support direct SQL comparison."
        raise NotImplementedError(msg)

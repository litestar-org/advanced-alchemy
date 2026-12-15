"""Base classes for password hashing backends."""

import abc
import contextlib
from enum import Enum
from typing import Any, Optional, Union, cast

from sqlalchemy import BinaryExpression, ColumnElement, FunctionElement, String, TypeDecorator, util
from sqlalchemy.sql.cache_key import NO_CACHE

_ARGON2_CACHE_ATTRS = ("time_cost", "memory_cost", "parallelism", "hash_len", "salt_len", "encoding", "type")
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
_UNHASHABLE = object()


class HashingBackend(abc.ABC):
    """Abstract base class for password hashing backends.

    This class defines the interface that all password hashing backends must implement.
    Concrete implementations should provide the actual hashing and verification logic.
    """

    @staticmethod
    def _ensure_bytes(value: Union[str, bytes]) -> bytes:
        if isinstance(value, str):
            return value.encode("utf-8")
        return value

    @abc.abstractmethod
    def hash(self, value: "Union[str, bytes]") -> "Union[str, Any]":
        """Hash the given value.

        Args:
            value: The plain text value to hash.

        Returns:
            Either a string (the hash) or a SQLAlchemy SQL expression for DB-side hashing.
        """

    @abc.abstractmethod
    def verify(self, plain: "Union[str, bytes]", hashed: str) -> bool:
        """Verify a plain text value against a hash.

        Args:
            plain: The plain text value to verify.
            hashed: The hash to verify against.

        Returns:
            True if the plain text matches the hash, False otherwise.
        """

    @abc.abstractmethod
    def needs_rehash(self, hashed: str) -> bool:
        """Return True if the stored hash should be regenerated with current parameters.

        Implementations MUST return False (never raise) for an unparsable or foreign
        hash so verification flows stay robust.

        Args:
            hashed: The stored hash string.

        Returns:
            True if the hash is stale and should be replaced after a successful verify.
        """

    @abc.abstractmethod
    def compare_expression(self, column: "ColumnElement[str]", plain: "Union[str, bytes]") -> "BinaryExpression[bool]":
        """Generate a SQLAlchemy expression for comparing a column with a plain text value.

        This is an optional advanced extension point for backends that can compare a hash
        server-side (for example a future pgcrypto ``crypt()`` backend). All shipped backends
        raise :exc:`NotImplementedError`; the standard client-side verify flow does not use it.

        Args:
            column: The SQLAlchemy column to compare.
            plain: The plain text value to compare against.

        Returns:
            A SQLAlchemy binary expression for the comparison.
        """


class HashedPassword:
    """Wrapper class for a hashed password.

    This class holds the hash string and provides a method to verify a plain text password against it.
    """

    def __hash__(self) -> int:
        return hash(self.hash_string)

    def __init__(self, hash_string: str, backend: "HashingBackend") -> None:
        """Initialize a HashedPassword object.

        Args:
            hash_string: The hash string.
            backend: The hashing backend to use for verification.
        """
        self.hash_string = hash_string
        self.backend = backend

    def verify(self, plain_password: "Union[str, bytes]") -> bool:
        """Verify a plain text password against this hash.

        Args:
            plain_password: The plain text password to verify.

        Returns:
            True if the password matches the hash, False otherwise.
        """
        return self.backend.verify(plain_password, self.hash_string)

    def verify_and_update(self, plain_password: "Union[str, bytes]") -> "tuple[bool, Optional[str]]":
        """Verify a password and return a fresh hash when the stored one is stale.

        Args:
            plain_password: The plain text password to verify.

        Returns:
            ``(False, None)`` if the password does not match; ``(True, None)`` if it matches
            and no rehash is needed; ``(True, new_hash)`` if it matches but the stored hash
            should be replaced with the returned value.
        """
        if not self.backend.verify(plain_password, self.hash_string):
            return (False, None)
        if self.backend.needs_rehash(self.hash_string):
            return (True, _PreHashedPassword(str(self.backend.hash(plain_password))))
        return (True, None)


class PasswordHash(TypeDecorator[str]):
    """SQLAlchemy TypeDecorator for storing hashed passwords in a database.

    This type provides transparent hashing of password values using the specified backend.
    It extends :class:`sqlalchemy.types.TypeDecorator` and implements String as its underlying type.
    """

    impl = String
    cache_ok = True

    def __init__(self, backend: "HashingBackend", length: int = 255) -> None:
        """Initialize the PasswordHash TypeDecorator.

        Args:
            backend: The hashing backend class to use
            length: The maximum length of the hash string. Defaults to 255.
        """
        self.length = length
        super().__init__(length=length)
        self.backend = backend

    def __repr__(self) -> str:
        """Return a reconstructable representation of the type.

        Uses ``type(self).__name__`` so subclasses (e.g. :class:`OneTimeCode`) render their
        own name; this keeps Alembic autogenerate from reconstructing the wrong type.
        """
        return f"{type(self).__name__}(backend=sa.{self.backend.__class__.__name__}(), length={self.length})"

    @property
    def python_type(self) -> "type[str]":
        """Returns the Python type for this type decorator.

        Returns:
            The Python string type.
        """
        return str

    @util.non_memoized_property
    def _static_cache_key(self) -> Any:
        raw_key: Any = super()._static_cache_key
        self.__dict__.pop("_static_cache_key", None)
        return _replace_backend_cache_key(raw_key, self.backend)

    def process_bind_param(self, value: Any, dialect: Any) -> "Union[str, FunctionElement[str], None]":
        """Process the value before binding it to the SQL statement.

        This method hashes the value using the specified backend.
        If the backend returns a SQLAlchemy FunctionElement (for DB-side hashing),
        it is returned directly. Otherwise, the hashed string is returned.

        Args:
            value: The value to process.
            dialect: The SQLAlchemy dialect.

        Returns:
            The hashed string, a SQLAlchemy FunctionElement, or None.
        """
        if value is None:
            return value

        if isinstance(value, HashedPassword):
            return value.hash_string

        if isinstance(value, _PreHashedPassword):
            return str(value)

        hashed_value = self.backend.hash(value)

        # Check if the backend returned a SQL function for DB-side hashing
        if isinstance(hashed_value, FunctionElement):
            return cast("FunctionElement[str]", hashed_value)

        # Otherwise, assume it's a string or HashedPassword object (convert to string)
        return str(hashed_value)

    def process_result_value(self, value: Any, dialect: Any) -> "Union[HashedPassword, None]":  # type: ignore[override]
        """Process the value after retrieving it from the database.

        This method wraps the hash string in a HashedPassword object.

        Args:
            value: The value to process.
            dialect: The SQLAlchemy dialect.

        Returns:
            A HashedPassword object or None if the input is None.
        """
        if value is None:
            return value
        # Ensure the retrieved value is a string before passing to HashedPassword
        return HashedPassword(str(value), self.backend)

    def compare_value(
        self, column: "ColumnElement[str]", plain_password: "Union[str, bytes]"
    ) -> "BinaryExpression[bool]":
        """Generate a SQLAlchemy expression for comparing a column with a plain text password.

        This is an optional advanced extension point for backends that can compare a hash
        server-side. All shipped backends (Argon2, Passlib, Pwdlib) raise
        :exc:`NotImplementedError`; the standard verify flow is client-side via
        :meth:`HashedPassword.verify` and does not use this.

        Args:
            column: The SQLAlchemy column to compare.
            plain_password: The plain text password to compare against.

        Returns:
            A SQLAlchemy binary expression for the comparison.

        Raises:
            NotImplementedError: For all shipped backends.
        """
        return self.backend.compare_expression(column, plain_password)


class _PreHashedPassword(str):
    """String subclass marking an already-hashed password returned by ``verify_and_update``."""

    __slots__ = ()


def _replace_backend_cache_key(raw_key: Any, backend: object) -> Any:
    """Return ``raw_key`` with its ``backend`` entry replaced by a hashable descriptor."""
    if raw_key is NO_CACHE:
        return NO_CACHE
    backend_key = _backend_cache_key(backend)
    if backend_key is NO_CACHE:
        return NO_CACHE
    filtered = tuple(item for item in raw_key[1:] if item[0] != "backend")
    return (raw_key[0], *filtered, ("backend", backend_key))


def _backend_cache_key(backend: object) -> Any:
    """Build a hashable cache-key descriptor for a hashing backend instance."""
    backend_cls = type(backend)
    module_name = backend_cls.__module__
    class_name = backend_cls.__name__
    backend_any = cast("Any", backend)
    result: Any = NO_CACHE

    if module_name == "advanced_alchemy.types.password_hash.bcrypt" and class_name == "BcryptHasher":
        result = (backend_cls, ("rounds", backend_any.rounds), ("prefix", backend_any.prefix))
    elif module_name == "advanced_alchemy.types.password_hash.argon2" and class_name == "Argon2Hasher":
        items = _extract_attr_key(backend_any.hasher, _ARGON2_CACHE_ATTRS)
        if items is not _UNHASHABLE:
            result = (backend_cls, *items)
    elif module_name == "advanced_alchemy.types.password_hash.passlib" and class_name == "PasslibHasher":
        to_dict = getattr(backend_any.context, "to_dict", None)
        if callable(to_dict):
            frozen = _freeze_cache_value(to_dict(), allow_containers=True)
            if frozen is not _UNHASHABLE:
                result = (backend_cls, frozen)
    elif module_name == "advanced_alchemy.types.password_hash.pwdlib" and class_name == "PwdlibHasher":
        if type(backend_any.hasher).__module__.startswith("pwdlib.hashers."):
            inner: Any = getattr(backend_any.hasher, "_hasher", backend_any.hasher)
            items = _extract_attr_key(inner, _PWDLIB_CACHE_ATTRS)
            if items is not _UNHASHABLE and items:
                result = (backend_cls, type(backend_any.hasher), *items)
    else:
        result = _custom_backend_cache_key(backend, backend_cls)

    if result is NO_CACHE:
        return NO_CACHE
    try:
        hash(result)
    except TypeError:
        return NO_CACHE
    return result


def _freeze_cache_value(value: object, *, allow_containers: bool = False) -> Any:
    """Convert scalar or snapshot configuration values into a hashable tuple."""
    frozen: Any = _UNHASHABLE
    if value is None or isinstance(value, (bool, int, float, str, bytes, Enum)):
        frozen = value
    elif isinstance(value, tuple):
        tuple_items = cast("tuple[object, ...]", value)
        items = tuple(_freeze_cache_value(item, allow_containers=allow_containers) for item in tuple_items)
        if all(item is not _UNHASHABLE for item in items):
            frozen = items
    elif isinstance(value, frozenset):
        set_items = cast("frozenset[object]", value)
        items = tuple(_freeze_cache_value(item, allow_containers=allow_containers) for item in set_items)
        if all(item is not _UNHASHABLE for item in items):
            frozen = ("frozenset", frozenset(items))
    elif allow_containers and isinstance(value, list):
        list_items = cast("list[object]", value)
        items = tuple(_freeze_cache_value(item, allow_containers=True) for item in list_items)
        if all(item is not _UNHASHABLE for item in items):
            frozen = items
    elif allow_containers and isinstance(value, dict):
        mapping = cast("dict[object, object]", value)
        entries: list[tuple[Any, Any]] = []
        valid = True
        for key, item in sorted(mapping.items(), key=lambda pair: repr(pair[0])):
            frozen_k = _freeze_cache_value(key, allow_containers=True)
            frozen_v = _freeze_cache_value(item, allow_containers=True)
            if frozen_k is _UNHASHABLE or frozen_v is _UNHASHABLE:
                valid = False
                break
            entries.append((frozen_k, frozen_v))
        if valid:
            frozen = tuple(entries)
    return frozen


def _extract_attr_key(obj: Any, attr_names: tuple[str, ...]) -> Any:
    items: list[tuple[str, Any]] = []
    for name in attr_names:
        if hasattr(obj, name):
            frozen = _freeze_cache_value(getattr(obj, name))
            if frozen is _UNHASHABLE:
                return _UNHASHABLE
            items.append((name, frozen))
    return tuple(items)


def _custom_backend_cache_key(backend: object, backend_cls: type[object]) -> Any:
    attrs: dict[str, object] = {}
    with contextlib.suppress(TypeError):
        attrs.update(vars(backend))
    for cls in backend_cls.__mro__:
        raw_slots = cls.__dict__.get("__slots__")
        if raw_slots is None:
            continue
        slot_names: tuple[str, ...] = (raw_slots,) if isinstance(raw_slots, str) else tuple(raw_slots)
        for slot_name in slot_names:
            if slot_name in ("__dict__", "__weakref__") or slot_name in attrs:
                continue
            attr_name = (
                f"_{cls.__name__.lstrip('_')}{slot_name}"
                if slot_name.startswith("__") and not slot_name.endswith("__")
                else slot_name
            )
            try:
                attrs[attr_name] = getattr(backend, attr_name)
            except AttributeError:
                continue
    if not attrs:
        return (backend_cls,)
    frozen_pairs: list[tuple[str, Any]] = []
    for name, value in sorted(attrs.items()):
        frozen = _freeze_cache_value(value, allow_containers=False)
        if frozen is _UNHASHABLE:
            return NO_CACHE
        frozen_pairs.append((name, frozen))
    return (backend_cls, *frozen_pairs)

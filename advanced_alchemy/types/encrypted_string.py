import abc
import base64
import hashlib
import hmac
import os
import threading
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional, Union
from weakref import WeakKeyDictionary

from sqlalchemy import String, Text, TypeDecorator, util
from sqlalchemy import bindparam as sa_bindparam
from sqlalchemy import func as sql_func
from sqlalchemy.sql.cache_key import NO_CACHE

from advanced_alchemy.exceptions import ImproperConfigurationError, IntegrityError, MissingDependencyError
from advanced_alchemy.types._cache_key import _static_type_cache_key  # pyright: ignore[reportPrivateUsage]
from advanced_alchemy.typing import CRYPTOGRAPHY_INSTALLED
from advanced_alchemy.utils.deprecation import warn_deprecation

if TYPE_CHECKING:
    from sqlalchemy.engine import Dialect


__all__ = (
    "DEFAULT_ENCRYPTION_KEY_ENV",
    "EncryptedString",
    "EncryptedText",
    "EncryptionBackend",
    "FernetBackend",
    "PGCryptoBackend",
    "get_default_encryption_key",
    "set_default_encryption_key",
)


class EncryptionBackend(abc.ABC):
    """Abstract base class for encryption backends.

    This class defines the interface that all encryption backends must implement.
    Concrete implementations should provide the actual encryption/decryption logic.

    Attributes:
        passphrase: The encryption passphrase used by the backend.
    """

    def mount_vault(self, key: "Union[str, bytes]") -> None:
        """Mounts the vault with the provided encryption key.

        Args:
            key: The encryption key used to initialize the backend.
        """
        if isinstance(key, str):
            key = key.encode()
        self.init_engine(key)

    @abc.abstractmethod
    def init_engine(self, key: "Union[bytes, str]") -> None:  # pragma: no cover
        """Initializes the encryption engine with the provided key.

        Args:
            key: The encryption key.

        Raises:
            NotImplementedError: If the method is not implemented by the subclass.
        """

    @abc.abstractmethod
    def encrypt(self, value: Any) -> str:  # pragma: no cover
        """Encrypts the given value.

        Args:
            value: The value to encrypt.

        Returns:
            The encrypted value.

        Raises:
            NotImplementedError: If the method is not implemented by the subclass.
        """

    @abc.abstractmethod
    def decrypt(self, value: Any) -> str:  # pragma: no cover
        """Decrypts the given value.

        Args:
            value: The value to decrypt.

        Returns:
            The decrypted value.

        Raises:
            NotImplementedError: If the method is not implemented by the subclass.
        """

    def bind_expression(self, bindvalue: Any) -> "Optional[Any]":
        """Returns a SQL expression that encrypts the bound parameter server-side.

        Client-side backends (which encrypt in :meth:`encrypt`) return ``None`` so the
        bound value is stored verbatim. Server-side backends override this to wrap the
        bind parameter in a database encryption function.

        Args:
            bindvalue: The bound parameter element.

        Returns:
            The wrapped SQL expression, or ``None`` for client-side backends.
        """
        return None

    def column_expression(self, column: Any) -> "Optional[Any]":
        """Returns a SQL expression that decrypts the column server-side.

        Client-side backends (which decrypt in :meth:`decrypt`) return ``None`` so the
        stored value is read verbatim. Server-side backends override this to wrap the
        column in a database decryption function.

        Args:
            column: The column element being read.

        Returns:
            The wrapped SQL expression, or ``None`` for client-side backends.
        """
        return None


class PGCryptoBackend(EncryptionBackend):
    """PostgreSQL pgcrypto-based encryption backend.

    This backend uses PostgreSQL's pgcrypto extension for encryption/decryption operations.
    Requires the pgcrypto extension to be installed in the database. Encryption and
    decryption run server-side via :meth:`bind_expression` and :meth:`column_expression`;
    the ASCII-armored ciphertext is stored as text so the column type is unchanged.

    Attributes:
        passphrase: The base64-encoded passphrase used for encryption and decryption.
    """

    def __init__(self) -> None:
        self.passphrase: str = ""
        self._key_param_type: Optional[_PGCryptoKeyParam] = None

    def set_key_resolver(self, resolver: "Optional[Callable[[Optional[Dialect]], str]]") -> None:
        """Bind a per-execution, dialect-aware passphrase resolver for server-side SQL expressions.

        Args:
            resolver: Callable receiving the runtime SQLAlchemy dialect and returning the base64 passphrase.
        """
        self._key_param_type = _PGCryptoKeyParam(resolver) if resolver is not None else None

    def init_engine(self, key: "Union[bytes, str]") -> None:
        """Initializes the pgcrypto engine with the provided key.

        Args:
            key: The encryption key.
        """
        if isinstance(key, str):
            key = key.encode()
        self.passphrase = base64.urlsafe_b64encode(key).decode("ascii")

    def encrypt(self, value: Any) -> str:
        """Returns the plaintext value to bind; encryption happens server-side.

        Args:
            value: The value to encrypt.

        Returns:
            The plaintext value passed to :meth:`bind_expression`.
        """
        if not isinstance(value, str):  # pragma: no cover
            return repr(value)
        return value

    def decrypt(self, value: Any) -> str:
        """Normalizes the server-decrypted value; decryption happens in SQL.

        Args:
            value: The value already decrypted by :meth:`column_expression`.

        Returns:
            The decrypted value.
        """
        if isinstance(value, bytes):  # pragma: no cover
            return value.decode("utf-8")
        if not isinstance(value, str):  # pragma: no cover
            return str(value)
        return value

    def bind_expression(self, bindvalue: Any) -> "Optional[Any]":
        """Wraps the bound parameter in ``armor(pgp_sym_encrypt(...))``.

        Args:
            bindvalue: The bound parameter element.

        Returns:
            The SQL expression producing ASCII-armored ciphertext.
        """
        passphrase_expr: Any = (
            sa_bindparam(
                "aa_pgcrypto_key",
                value=_PGCRYPTO_KEY_SENTINEL,
                unique=True,
                type_=self._key_param_type,
            )
            if self._key_param_type is not None
            else self.passphrase
        )
        return sql_func.armor(sql_func.pgp_sym_encrypt(bindvalue, passphrase_expr))

    def column_expression(self, column: Any) -> "Optional[Any]":
        """Wraps the column in ``pgp_sym_decrypt(dearmor(...))``.

        Args:
            column: The column element being read.

        Returns:
            The SQL expression producing the decrypted plaintext.
        """
        passphrase_expr: Any = (
            sa_bindparam(
                "aa_pgcrypto_key",
                value=_PGCRYPTO_KEY_SENTINEL,
                unique=True,
                type_=self._key_param_type,
            )
            if self._key_param_type is not None
            else self.passphrase
        )
        return sql_func.pgp_sym_decrypt(sql_func.dearmor(column), passphrase_expr)


class FernetBackend(EncryptionBackend):
    """Fernet-based encryption backend.

    This backend uses the Python cryptography library's Fernet implementation
    for encryption/decryption operations. Provides authenticated symmetric
    encryption (AES-128-CBC + HMAC-SHA256). The key is derived from the
    provided passphrase with a single SHA256 digest.

    Attributes:
        key: The base64-encoded key used for encryption and decryption.
        fernet: The Fernet instance used for encryption/decryption.
    """

    def __init__(self) -> None:
        """Initializes the Fernet backend.

        Raises:
            MissingDependencyError: If the ``cryptography`` package is not installed.
        """
        if not CRYPTOGRAPHY_INSTALLED:
            raise MissingDependencyError(package="cryptography")

    def mount_vault(self, key: "Union[str, bytes]") -> None:
        """Mounts the vault with the provided encryption key.

        This method hashes the key using SHA256 before initializing the engine.

        Args:
            key: The encryption key.
        """
        if isinstance(key, str):
            key = key.encode()
        engine_key = hashlib.sha256(key).digest()
        self.init_engine(engine_key)

    def init_engine(self, key: "Union[bytes, str]") -> None:
        """Initializes the Fernet engine with the provided key.

        Args:
            key: The encryption key.
        """
        from cryptography.fernet import Fernet

        if isinstance(key, str):
            key = key.encode()
        self.key = base64.urlsafe_b64encode(key)
        self.fernet = Fernet(self.key)

    def encrypt(self, value: Any) -> str:
        """Encrypts the given value using Fernet.

        Args:
            value: The value to encrypt.

        Returns:
            The encrypted value.
        """
        if not isinstance(value, str):
            value = repr(value)
        value = value.encode()
        encrypted = self.fernet.encrypt(value)
        return encrypted.decode("utf-8")

    def decrypt(self, value: Any) -> str:
        """Decrypts the given value using Fernet.

        Args:
            value: The value to decrypt.

        Returns:
            The decrypted value.
        """
        if not isinstance(value, str):  # pragma: no cover
            value = str(value)
        decrypted: Union[str, bytes] = self.fernet.decrypt(value.encode())
        if not isinstance(decrypted, str):
            decrypted = decrypted.decode("utf-8")  # pyright: ignore[reportAttributeAccessIssue]
        return decrypted


DEFAULT_ENCRYPTION_KEY = os.urandom(32)
DEFAULT_ENCRYPTION_KEY_ENV = "ADVANCED_ALCHEMY_ENCRYPTION_KEY"
_FALLBACK_ENCRYPTION_KEY_ENV = "SECRET_KEY"
_FALLBACK_ENCRYPTION_KEY_INFO = b"advanced-alchemy-encrypted-string-enc-v1"

_PGCRYPTO_KEY_SENTINEL = "__aa_pgcrypto_key__"
_default_encryption_key_lock = threading.Lock()
_default_encryption_key_state: dict[str, Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]]] = {"key": None}
_dialect_encryption_keys: "WeakKeyDictionary[Dialect, Union[str, bytes, Callable[[], Union[str, bytes]]]]" = (
    WeakKeyDictionary()
)


class _PGCryptoKeyParam(TypeDecorator[str]):
    """Bind parameter type that resolves the pgcrypto passphrase per execution and dialect."""

    impl = String
    cache_ok = True

    def __init__(self, resolver: Callable[[Optional["Dialect"]], str]) -> None:
        super().__init__()
        self.resolver = resolver

    def process_bind_param(self, value: Any, dialect: "Dialect") -> str:
        return self.resolver(dialect)

    def process_literal_param(self, value: Any, dialect: "Dialect") -> str:
        return self.resolver(dialect)


def register_dialect_encryption_key(
    dialect: "Dialect",
    key: "Union[str, bytes, Callable[[], Union[str, bytes]]]",
) -> None:
    """Associate an encryption key or callable with a specific SQLAlchemy engine dialect."""
    with _default_encryption_key_lock:
        _dialect_encryption_keys[dialect] = key


def set_default_encryption_key(
    key: "Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]]",
) -> None:
    """Configure the process-wide default encryption key used by encrypted column types.

    Args:
        key: A static key (``str`` or ``bytes``), a zero-argument callable returning one,
            or ``None`` to clear the process-wide default.
    """
    with _default_encryption_key_lock:
        _default_encryption_key_state["key"] = key


def get_default_encryption_key() -> "Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]]":
    """Return the configured process-wide default encryption key, if any.

    Returns:
        The configured key or callable, or ``None`` if no process-wide default is set.
    """
    with _default_encryption_key_lock:
        return _default_encryption_key_state["key"]


class _VaultState:
    """Mounted-key state shared by an ``EncryptedString`` and its per-dialect copies."""

    __slots__ = ("key", "lock")

    def __init__(self) -> None:
        self.key: Optional[Union[str, bytes]] = None
        self.lock = threading.Lock()


class EncryptedString(TypeDecorator[str]):
    """SQLAlchemy TypeDecorator for storing encrypted string values in a database.

    This type provides transparent encryption/decryption of string values using the specified backend.
    It extends :class:`sqlalchemy.types.TypeDecorator` and implements String as its underlying type.

    When ``key`` is omitted, the key is resolved lazily when the vault is mounted in the following order:

    1. Explicit ``key`` argument (if provided; called if callable).
    2. Explicit ``key_env`` environment variable (when passed to the constructor; missing or empty raises).
    3. Engine-scoped key configured via ``SQLAlchemy*Config(encryption_key=...)`` (called if callable).
    4. Process-wide default configured via :func:`set_default_encryption_key` (called if callable).
    5. Default ``ADVANCED_ALCHEMY_ENCRYPTION_KEY`` environment variable (empty raises),
       then a key derived via HMAC-SHA256 from non-empty ``SECRET_KEY`` when ``key_env`` is omitted
       (disallowed by :class:`TOTPSecret`).
    6. Deprecated process-random fallback key (scheduled for removal in 2.0.0; disallowed by :class:`TOTPSecret`).

    Args:
        key: Optional encryption key (``str``, ``bytes``, or callable returning either).
        backend: The encryption backend class to use. Defaults to :class:`FernetBackend`.
        length: The length of the unencrypted string. This is used for documentation and validation purposes only, as encrypted strings will be longer.
        key_env: Optional environment variable name consulted for key lookup. When explicitly passed,
            the variable must be set and non-empty. When omitted, ``ADVANCED_ALCHEMY_ENCRYPTION_KEY``
            is consulted first (empty raises), followed by non-empty ``SECRET_KEY``.
        **kwargs: Additional arguments passed to the underlying String type.

    Attributes:
        key: The explicitly configured encryption key, or ``None`` when resolved lazily.
        backend: The encryption backend instance.
        length: The unencrypted string length.
        key_env: The environment variable name used for fallback key lookup.
    """

    impl = String
    cache_ok = True
    _allow_random_default_key: ClassVar[bool] = True
    _allow_secret_key_fallback: ClassVar[bool] = True

    def __init__(
        self,
        key: "Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]]" = None,
        backend: "type[EncryptionBackend]" = FernetBackend,
        length: "Optional[int]" = None,
        key_env: "Optional[str]" = None,
        **kwargs: Any,
    ) -> None:
        """Initializes the EncryptedString TypeDecorator.

        Args:
            key: Optional encryption key (``str``, ``bytes``, or callable returning either).
            backend: The encryption backend class to use. Defaults to :class:`FernetBackend`.
            length: The length of the unencrypted string. This is used for documentation and validation purposes only.
            key_env: Optional environment variable name consulted for key lookup.
            **kwargs: Additional arguments passed to the underlying String type.
        """
        super().__init__()
        self.key = key
        self.backend = backend()
        self.length = length
        self._explicit_key_env = key_env is not None
        self.key_env = DEFAULT_ENCRYPTION_KEY_ENV if key_env is None else key_env
        self._base_cache_key: Optional[tuple[Any, ...]] = None
        self._vault = _VaultState()
        if isinstance(self.backend, PGCryptoBackend):
            self.backend.set_key_resolver(self._resolve_pgcrypto_passphrase)

    @property
    def python_type(self) -> type[str]:
        """Returns the Python type for this type decorator.

        Returns:
            The Python string type.
        """
        return str

    def load_dialect_impl(self, dialect: "Dialect") -> Any:
        """Loads the appropriate dialect implementation based on the database dialect.

        Note: The actual column length will be larger than the specified length due to encryption overhead.
        For most encryption methods, the encrypted string will be approximately 1.35x longer than the original.

        Args:
            dialect: The SQLAlchemy dialect.

        Returns:
            The dialect-specific type descriptor.
        """
        if dialect.name in {"mysql", "mariadb"}:
            return dialect.type_descriptor(Text())
        if dialect.name == "oracle":
            return dialect.type_descriptor(String(length=4000))
        return dialect.type_descriptor(String())

    def process_bind_param(self, value: Any, dialect: "Dialect") -> "Union[str, None]":
        """Processes the value before binding it to the SQL statement.

        This method encrypts the value using the specified backend and validates length if specified.

        Args:
            value: The value to process.
            dialect: The SQLAlchemy dialect.

        Raises:
            IntegrityError: If the unencrypted value exceeds the maximum length.

        Returns:
            The encrypted value or ``None`` if the input is ``None``.
        """
        if value is None:
            return value

        if self.length is not None and len(value if isinstance(value, str) else str(value)) > self.length:
            msg = f"Unencrypted value exceeds maximum unencrypted length of {self.length}"
            raise IntegrityError(msg)

        vault = self._vault
        if self.key is not None and self.key is vault.key:
            return self.backend.encrypt(value)
        with vault.lock:
            self._mount_vault_unlocked(dialect)
            return self.backend.encrypt(value)

    def process_result_value(self, value: Any, dialect: "Dialect") -> "Union[str, None]":
        """Processes the value after retrieving it from the database.

        This method decrypts the value using the specified backend.

        Args:
            value: The value to process.
            dialect: The SQLAlchemy dialect.

        Returns:
            The decrypted value or ``None`` if the input is ``None``.
        """
        if value is None:
            return value
        vault = self._vault
        if self.key is not None and self.key is vault.key:
            return self.backend.decrypt(value)
        with vault.lock:
            self._mount_vault_unlocked(dialect)
            return self.backend.decrypt(value)

    def mount_vault(self, dialect: "Optional[Dialect]" = None) -> None:
        """Mounts the vault with the resolved encryption key.

        Resolves the key lazily and reuses the mounted backend state as long as the
        resolved key is unchanged. Guarded by an internal lock for thread safety.

        Args:
            dialect: Optional SQLAlchemy dialect used to look up engine-scoped config keys.
        """
        with self._vault.lock:
            self._mount_vault_unlocked(dialect)

    def bind_expression(self, bindparam: Any) -> "Optional[Any]":
        """Wraps the bound parameter with the backend's server-side encryption, if any.

        For client-side backends the parameter is returned unchanged so it compiles to a
        plain placeholder; server-side backends wrap it in a database encryption function.

        Args:
            bindparam: The bound parameter element.

        Returns:
            The wrapped SQL expression for server-side backends, otherwise the bound parameter.
        """
        if type(self.backend).bind_expression is EncryptionBackend.bind_expression:
            return bindparam
        if isinstance(self.backend, PGCryptoBackend):
            wrapped = self.backend.bind_expression(bindparam)
            return wrapped if wrapped is not None else bindparam
        with self._vault.lock:
            self._mount_vault_unlocked()
            wrapped = self.backend.bind_expression(bindparam)
            return wrapped if wrapped is not None else bindparam

    def column_expression(self, column: Any) -> "Optional[Any]":
        """Wraps the column read with the backend's server-side decryption, if any.

        For client-side backends the column is returned unchanged; server-side backends
        wrap it in a database decryption function.

        Args:
            column: The column element being read.

        Returns:
            The wrapped SQL expression for server-side backends, otherwise the column.
        """
        if type(self.backend).column_expression is EncryptionBackend.column_expression:
            return column
        if isinstance(self.backend, PGCryptoBackend):
            wrapped = self.backend.column_expression(column)
            return wrapped if wrapped is not None else column
        with self._vault.lock:
            self._mount_vault_unlocked()
            wrapped = self.backend.column_expression(column)
            return wrapped if wrapped is not None else column

    def _resolve_pgcrypto_passphrase(self, dialect: "Optional[Dialect]" = None) -> str:
        resolved_key = self._resolve_key(dialect)
        key_bytes = resolved_key.encode() if isinstance(resolved_key, str) else resolved_key
        return base64.urlsafe_b64encode(key_bytes).decode("ascii")

    def _mount_vault_unlocked(self, dialect: "Optional[Dialect]" = None) -> None:
        resolved_key = self._resolve_key(dialect)
        if self._vault.key is not None and resolved_key == self._vault.key:
            return
        self.backend.mount_vault(resolved_key)
        self._vault.key = resolved_key

    @util.non_memoized_property
    def _static_cache_key(self) -> Any:
        uses_dynamic_pgcrypto_param = (
            type(self.backend) is PGCryptoBackend and self.backend._key_param_type is not None  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        )
        has_unparameterized_server_expr = not uses_dynamic_pgcrypto_param and (
            type(self.backend).bind_expression is not EncryptionBackend.bind_expression
            or type(self.backend).column_expression is not EncryptionBackend.column_expression
        )
        if (self.key is None or callable(self.key)) and has_unparameterized_server_expr:
            return NO_CACHE
        base_key = self._base_cache_key
        if base_key is None:
            raw_key: Any = _static_type_cache_key(
                self,
                exclude=("key",),
                extra=(("explicit_key_env", self._explicit_key_env),),
            )
            if raw_key is NO_CACHE:
                return NO_CACHE
            base_key = raw_key
            self._base_cache_key = base_key
        return base_key

    def _resolve_key(self, dialect: "Optional[Dialect]" = None) -> "Union[str, bytes]":
        """Resolve the encryption key according to precedence order.

        Args:
            dialect: Optional SQLAlchemy dialect used for engine-scoped config key lookup.

        Raises:
            ImproperConfigurationError: If an explicitly configured key, explicit ``key_env``,
                engine-scoped config key, default key, or set environment variable is empty/missing,
                or if the type disallows the deprecated process-random fallback key and no key is configured.

        Returns:
            The resolved encryption key.
        """
        resolved = self._resolve_configured_key(dialect)
        if resolved is not None:
            return resolved

        if not self._allow_random_default_key:
            env_hint = (
                f"{self.key_env} or {_FALLBACK_ENCRYPTION_KEY_ENV}" if self._allow_secret_key_fallback else self.key_env
            )
            msg = (
                f"{type(self).__name__} requires an encryption key. Provide an explicit 'key', "
                f"configure set_default_encryption_key() / SQLAlchemy*Config(encryption_key=...), "
                f"or set the {env_hint} environment variable."
            )
            raise ImproperConfigurationError(msg)

        warn_deprecation(
            version="1.11.0",
            deprecated_name="EncryptedString(key=<default>)",
            kind="parameter",
            removal_in="2.0.0",
            alternative=(
                f"an explicit key (str/bytes or callable), set_default_encryption_key(), "
                f"SQLAlchemy*Config(encryption_key=...), or the {self.key_env} / "
                f"{_FALLBACK_ENCRYPTION_KEY_ENV} environment variable"
            ),
            info="The random default key changes on every process restart, making previously written rows undecryptable. Provide a stable key.",
        )
        return DEFAULT_ENCRYPTION_KEY

    def _resolve_configured_key(self, dialect: "Optional[Dialect]") -> "Optional[Union[str, bytes]]":
        if self.key is not None:
            resolved = self.key() if callable(self.key) else self.key
            if not resolved:
                msg = "Encryption key must not be empty."
                raise ImproperConfigurationError(msg)
            return resolved

        if self._explicit_key_env:
            env_key = os.environ.get(self.key_env)
            if not env_key:
                msg = f"Environment variable '{self.key_env}' must be set and non-empty for {type(self).__name__}."
                raise ImproperConfigurationError(msg)
            return env_key

        dialect_key: Optional[Union[str, bytes, Callable[[], Union[str, bytes]]]] = None
        if dialect is not None:
            with _default_encryption_key_lock:
                dialect_key = _dialect_encryption_keys.get(dialect)
        if dialect_key is not None:
            resolved = dialect_key() if callable(dialect_key) else dialect_key
            if not resolved:
                msg = "Engine encryption key must not be empty."
                raise ImproperConfigurationError(msg)
            return resolved

        default_key = get_default_encryption_key()
        if default_key is not None:
            resolved = default_key() if callable(default_key) else default_key
            if not resolved:
                msg = "Default encryption key must not be empty."
                raise ImproperConfigurationError(msg)
            return resolved

        if self.key_env in os.environ:
            env_key = os.environ[self.key_env]
            if not env_key:
                msg = f"Environment variable '{self.key_env}' must not be empty."
                raise ImproperConfigurationError(msg)
            return env_key

        fallback_key = os.environ.get(_FALLBACK_ENCRYPTION_KEY_ENV) if self._allow_secret_key_fallback else None
        return (
            hmac.new(fallback_key.encode("utf-8"), _FALLBACK_ENCRYPTION_KEY_INFO, hashlib.sha256).digest()
            if fallback_key
            else None
        )

    def __repr__(self) -> str:
        """Return a secret-safe reconstructable representation of the type.

        Uses ``type(self).__name__`` so subclasses (e.g. :class:`EncryptedText`) render their
        own name for Alembic autogenerate, omits ``key`` so secrets are never written into
        migrations or logs, and includes ``key_env`` when customized.
        """
        parts = [f"backend={self.backend.__class__.__name__}", f"length={self.length}"]
        if self._explicit_key_env:
            parts.append(f"key_env={self.key_env!r}")
        return f"{type(self).__name__}({', '.join(parts)})"


class EncryptedText(EncryptedString):
    """SQLAlchemy TypeDecorator for storing encrypted text/CLOB values in a database.

    This type provides transparent encryption/decryption of text values using the specified backend.
    It extends :class:`EncryptedString` and implements Text as its underlying type.
    This is suitable for storing larger encrypted text content compared to EncryptedString.

    Args:
        key: Optional encryption key (``str``, ``bytes``, or callable returning either).
        backend: The encryption backend class to use. Defaults to :class:`FernetBackend`.
        length: Optional maximum unencrypted string length for validation.
        key_env: Environment variable name consulted when no explicit or default key is configured.
        **kwargs: Additional arguments passed to the underlying Text type.
    """

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect: "Dialect") -> Any:
        """Loads the appropriate dialect implementation for Text type.

        Args:
            dialect: The SQLAlchemy dialect.

        Returns:
            The dialect-specific Text type descriptor.
        """
        return dialect.type_descriptor(Text())

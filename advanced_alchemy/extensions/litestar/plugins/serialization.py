import contextlib
import threading
from types import MemberDescriptorType
from typing import TYPE_CHECKING, Any, Optional

from litestar.plugins import InitPluginProtocol, SerializationPlugin
from litestar.typing import FieldDefinition
from sqlalchemy.orm import DeclarativeBase

import advanced_alchemy.typing as aa_typing
from advanced_alchemy.extensions.litestar.dto import SQLAlchemyDTO
from advanced_alchemy.extensions.litestar.plugins import _slots_base
from advanced_alchemy.typing import _UUIDUtilsStub  # pyright: ignore[reportPrivateUsage]
from advanced_alchemy.utils.serialization import get_default_type_encoders

if TYPE_CHECKING:
    from collections.abc import Callable

    from litestar.config.app import AppConfig


def _get_aa_type_encoders() -> "dict[type, Callable[[Any], Any]]":
    """Return Advanced Alchemy's built-in Litestar type encoders.

    These cover database-specific types (asyncpg's ``pgproto.UUID``,
    ``uuid_utils.UUID``) that need explicit serialization to JSON-friendly
    forms.  They are merged into ``AppConfig.type_encoders`` with lower
    precedence than user-supplied encoders.
    """
    encoders: dict[type, Callable[[Any], Any]] = get_default_type_encoders(load_optional=True)
    encoders.update(_get_aa_litestar_type_encoders())
    return encoders


def _get_uuid_utils_type() -> "Optional[type[Any]]":
    """Resolve ``uuid_utils.UUID`` lazily, returning ``None`` when unavailable or stubbed."""
    if not aa_typing.UUID_UTILS_INSTALLED:
        return None
    uuid_cls: Any = aa_typing.UUIDUtils
    if not isinstance(uuid_cls, type) or uuid_cls is _UUIDUtilsStub:
        return None
    return uuid_cls


def _get_aa_litestar_type_encoders() -> "dict[type, Callable[[Any], Any]]":
    """Return Litestar-only compatibility encoders for database UUID types."""
    encoders: dict[type, Callable[[Any], Any]] = {}

    with contextlib.suppress(ImportError):
        from asyncpg.pgproto import pgproto  # pyright: ignore[reportMissingImports]

        encoders[pgproto.UUID] = str

    uuid_utils_cls = _get_uuid_utils_type()
    if uuid_utils_cls is not None:
        encoders[uuid_utils_cls] = str

    return encoders


def _is_uuid_utils_uuid_type(value: Any) -> bool:
    uuid_utils_cls = _get_uuid_utils_type()
    return uuid_utils_cls is not None and value is uuid_utils_cls


def _decode_uuid_utils_uuid(target_type: type, value: Any) -> Any:
    return target_type(str(value))


def _get_aa_type_decoders() -> "list[tuple[Callable[[Any], bool], Callable[[type, Any], Any]]]":
    """Return Advanced Alchemy's built-in Litestar type decoders.

    Currently covers ``uuid_utils.UUID`` for request-side parsing.  Decoders
    are merged into ``AppConfig.type_decoders`` with lower precedence than
    user-supplied decoders.
    """
    return [(_is_uuid_utils_uuid_type, _decode_uuid_utils_uuid)] if _get_uuid_utils_type() is not None else []


def merge_aa_litestar_type_encoders(app_config: "AppConfig", *, include_default_encoders: bool) -> None:
    """Merge AA's Litestar encoders/decoders into app config.

    User-supplied encoders and decoders keep precedence.  ``include_default_encoders``
    is enabled by ``SQLAlchemySerializationPlugin``; ``SQLAlchemyInitPlugin`` uses
    the UUID-only path to preserve its released direct-registration behavior.
    """
    aa_encoders = _get_aa_type_encoders() if include_default_encoders else _get_aa_litestar_type_encoders()
    aa_decoders = _get_aa_type_decoders()
    app_config.type_encoders = {**aa_encoders, **(app_config.type_encoders or {})}

    type_decoders = list(app_config.type_decoders or [])
    for decoder in aa_decoders:
        if decoder not in type_decoders:
            type_decoders.append(decoder)
    app_config.type_decoders = type_decoders


_PLUGIN_LOCK_INIT = threading.Lock()


class SQLAlchemySerializationPlugin(SerializationPlugin, InitPluginProtocol, _slots_base.SlotsBase):
    def __init__(self) -> None:
        self._type_dto_map: dict[type[DeclarativeBase], type[SQLAlchemyDTO[Any]]] = {}
        self._type_dto_lock = threading.Lock()

    def __getstate__(self) -> "tuple[Optional[dict[str, Any]], dict[str, Any]]":
        """Serialize plugin state without its synchronization lock."""
        slot_state = {
            name: getattr(self, name)
            for base in type(self).__mro__
            for name, descriptor in vars(base).items()
            if isinstance(descriptor, MemberDescriptorType) and name != "_type_dto_lock" and hasattr(self, name)
        }
        return getattr(self, "__dict__", None), slot_state

    def __setstate__(self, state: "tuple[Optional[dict[str, Any]], dict[str, Any]]") -> None:
        """Restore plugin state and create a fresh synchronization lock."""
        dict_state, slot_state = state
        if dict_state is not None:
            for key, value in dict_state.items():
                setattr(self, key, value)
        for name, value in slot_state.items():
            setattr(self, name, value)
        self._type_dto_lock = threading.Lock()

    def on_app_init(self, app_config: "AppConfig") -> "AppConfig":
        """Register Advanced Alchemy's built-in type encoders and decoders.

        AA encoders/decoders are added with lower precedence so user-supplied
        ``type_encoders`` / ``type_decoders`` on the application config win.
        """
        merge_aa_litestar_type_encoders(app_config, include_default_encoders=True)
        return app_config

    def supports_type(self, field_definition: FieldDefinition) -> bool:
        return (
            field_definition.is_collection and field_definition.has_inner_subclass_of(DeclarativeBase)
        ) or field_definition.is_subclass_of(DeclarativeBase)

    def create_dto_for_type(self, field_definition: FieldDefinition) -> type[SQLAlchemyDTO[Any]]:
        # assumes that the type is a container of SQLAlchemy models or a single SQLAlchemy model
        annotation = next(
            (
                inner_type.annotation
                for inner_type in field_definition.inner_types
                if inner_type.is_subclass_of(DeclarativeBase)
            ),
            field_definition.annotation,
        )
        cached = self._type_dto_map.get(annotation)
        if cached is not None:
            return cached

        with self._get_type_dto_lock():
            cached = self._type_dto_map.get(annotation)
            if cached is not None:
                return cached
            self._type_dto_map[annotation] = dto_type = SQLAlchemyDTO[annotation]  # type:ignore[valid-type]
            return dto_type

    def _get_type_dto_lock(self) -> threading.Lock:
        """Return the per-instance DTO lock, creating one for subclasses that skip ``super().__init__``."""
        lock: Optional[threading.Lock] = getattr(self, "_type_dto_lock", None)
        if lock is not None:
            return lock
        with _PLUGIN_LOCK_INIT:
            lock = getattr(self, "_type_dto_lock", None)
            if lock is None:
                lock = threading.Lock()
                self._type_dto_lock = lock
            return lock

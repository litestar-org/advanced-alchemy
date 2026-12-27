"""Shared SQLAlchemy static cache-key helpers for custom column types."""

from __future__ import annotations

import inspect
import threading
import types
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from sqlalchemy import util
from sqlalchemy.sql.cache_key import NO_CACHE
from sqlalchemy.sql.type_api import ExternalType, TypeEngine

if TYPE_CHECKING:
    from collections.abc import Collection

__all__ = ("_check_type_cache_ok", "_static_type_cache_key")

_TYPE_INIT_PARAMS_CACHE: WeakKeyDictionary[type[Any], tuple[str, ...]] = WeakKeyDictionary()
_TYPE_INIT_PARAMS_LOCK = threading.Lock()


def _collect_init_param_names(cls: type[Any], seen: set[str], *, toplevel: bool = True) -> bool:
    """Collect positional and keyword-only ``__init__`` parameter names along ``cls`` bases."""
    ctr = cls.__dict__.get("__init__", False)
    has_init = isinstance(ctr, types.FunctionType)

    if has_init:
        code = ctr.__code__
        nargs = code.co_argcount + code.co_kwonlyargcount
        seen.update(code.co_varnames[:nargs])
        has_kw = bool(code.co_flags & inspect.CO_VARKEYWORDS)
        if not has_kw and not toplevel:
            return False
    else:
        has_kw = False

    if not has_init or has_kw:
        for base in cls.__bases__:
            if not _collect_init_param_names(base, seen, toplevel=False):
                break

    seen.discard("self")
    return True


def _get_type_init_param_names(cls: type[Any]) -> tuple[str, ...]:
    """Return cached positional and keyword-only ``__init__`` parameter names for ``cls``."""
    cached = _TYPE_INIT_PARAMS_CACHE.get(cls)
    if cached is not None:
        return cached
    with _TYPE_INIT_PARAMS_LOCK:
        cached = _TYPE_INIT_PARAMS_CACHE.get(cls)
        if cached is not None:
            return cached
        names: set[str] = set()
        _collect_init_param_names(cls, names)
        result = tuple(sorted(names))
        _TYPE_INIT_PARAMS_CACHE[cls] = result
        return result


def _check_type_cache_ok(type_obj: TypeEngine[Any]) -> bool:
    """Check own-dict ``cache_ok`` following SQLAlchemy ``ExternalType`` semantics."""
    cls = type(type_obj)
    cache_ok = cls.__dict__.get("cache_ok", None)
    if cache_ok is True:
        return True
    if cache_ok is None:
        for subtype in cls.__mro__:
            if ExternalType in subtype.__bases__:
                break
        else:
            subtype = cls.__mro__[1]
        util.warn(
            f"{subtype.__name__} {type_obj!r} will not produce a cache key because "
            "the ``cache_ok`` attribute is not set to True.  This can "
            "have significant performance implications including some "
            "performance degradations in comparison to prior SQLAlchemy "
            "versions.  Set this attribute to True if this type object's "
            "state is safe to use in a cache key, or False to "
            "disable this warning.",
            code="cprf",
        )
    return False


def _static_type_cache_key(
    type_obj: TypeEngine[Any],
    *,
    extra: tuple[tuple[str, Any], ...] = (),
    exclude: Collection[str] = (),
    check_cache_ok: bool = True,
) -> Any:
    """Build a SQLAlchemy ``_static_cache_key`` without mutating ``type_obj.__dict__``.

    Unlike ``TypeEngine._static_cache_key``, this helper includes keyword-only ``__init__``
    parameters and never writes transient entries into ``type_obj.__dict__``.
    """
    if check_cache_ok and not _check_type_cache_ok(type_obj):
        return NO_CACHE
    cls = type(type_obj)
    names = _get_type_init_param_names(cls)
    obj_dict = type_obj.__dict__
    items: list[tuple[str, Any]] = []
    for name in names:
        if name.startswith("_") or name in exclude or name not in obj_dict:
            continue
        value = obj_dict[name]
        if value is None:
            continue
        if isinstance(value, TypeEngine):
            nested_key = value._static_cache_key  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
            if nested_key is NO_CACHE:
                return NO_CACHE
            items.append((name, nested_key))
        else:
            items.append((name, value))
    if extra:
        items.extend(extra)
    return (cls, *items)

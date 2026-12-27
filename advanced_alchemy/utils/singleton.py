import threading
import weakref
from typing import Any, ClassVar, TypeVar, cast

_T = TypeVar("_T")


class SingletonMeta(type):
    """Metaclass for singleton pattern."""

    _instances: dict[type, object] = {}
    _lock: ClassVar[threading.Lock] = threading.Lock()
    _locks: ClassVar[weakref.WeakKeyDictionary[type, threading.RLock]] = weakref.WeakKeyDictionary()

    def __call__(cls: type[_T], *args: Any, **kwargs: Any) -> _T:
        """Call method for the singleton metaclass.

        Args:
            cls: The class being instantiated.
            *args: Positional arguments for the class constructor.
            **kwargs: Keyword arguments for the class constructor.

        Returns:
            The singleton instance of the class.
        """
        cached = SingletonMeta._instances.get(cls)
        if cached is not None:
            return cast("_T", cached)

        with SingletonMeta._lock:
            class_lock = SingletonMeta._locks.get(cls)
            if class_lock is None:
                class_lock = threading.RLock()
                SingletonMeta._locks[cls] = class_lock

        with class_lock:
            instances = SingletonMeta._instances
            cached = instances.get(cls)
            if cached is not None:
                return cast("_T", cached)
            instance = super().__call__(*args, **kwargs)  # type: ignore[misc]
            instances[cls] = instance
            return cast("_T", instance)

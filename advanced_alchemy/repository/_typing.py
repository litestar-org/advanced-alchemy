"""Repository typing utilities for optional dependency support.

Provides stub and real implementations for numpy array detection and
equality comparison, used by repository update routines to detect
changes in pgvector and other array-based columns.
"""

import sys
from typing import Any

from advanced_alchemy.typing import NUMPY_INSTALLED


def is_numpy_array_stub(value: Any) -> bool:  # pragma: no cover
    """Check if value has numpy array-like characteristics (fallback implementation).

    When numpy is not installed, this checks for basic array-like attributes
    that indicate the value might be an array that needs special comparison handling.

    Args:
        value: Value to check.

    Returns:
        bool: True if value appears to be array-like.
    """
    return hasattr(value, "__array__") and hasattr(value, "dtype")  # pragma: no cover


def arrays_equal_stub(a: Any, b: Any) -> bool:
    """Fallback array equality comparison when numpy is not installed.

    When numpy is not available, we can't properly compare arrays,
    so we default to considering them different to trigger updates.
    This ensures safety but may cause unnecessary updates.

    Args:
        a: First value to compare.
        b: Second value to compare.

    Returns:
        bool: Always False when numpy is not available.
    """
    _, _ = a, b
    return False  # pragma: no cover


def is_numpy_array(value: Any) -> bool:
    """Check if value is a numpy array without importing numpy at module startup.

    Args:
        value: Value to check.

    Returns:
        bool: True if value is a numpy ndarray or array-like fallback.
    """
    if NUMPY_INSTALLED:
        np_module = sys.modules.get("numpy")
        if np_module is None:
            return False
        ndarray = getattr(np_module, "ndarray", None)
        if isinstance(ndarray, type):
            return isinstance(value, ndarray)
        return False
    return is_numpy_array_stub(value)


def arrays_equal(a: Any, b: Any) -> bool:
    """Compare numpy arrays when numpy is loaded, otherwise fall back safely.

    Args:
        a: First array to compare.
        b: Second array to compare.

    Returns:
        bool: True if arrays are equal.
    """
    if NUMPY_INSTALLED:
        np_module = sys.modules.get("numpy")
        if np_module is not None:
            array_equal = getattr(np_module, "array_equal", None)
            if callable(array_equal):
                return bool(array_equal(a, b))
    return arrays_equal_stub(a, b)


__all__ = (
    "NUMPY_INSTALLED",
    "arrays_equal",
    "arrays_equal_stub",
    "is_numpy_array",
    "is_numpy_array_stub",
)

"""General utility functions."""

import re
import unicodedata
from functools import lru_cache
from typing import Optional

__all__ = (
    "camelize",
    "check_email",
    "slugify",
)

_SLUGIFY_STRIP_RE = re.compile(r"[^\w\s-]")
_SLUGIFY_HYPHEN_RE = re.compile(r"[-\s]+")


def check_email(email: str) -> str:
    """Validate an email.

    Very simple email validation.

    Args:
        email: The email to validate.

    Raises:
        ValueError: If the email is invalid.

    Returns:
        The validated email.
    """
    if "@" not in email:
        msg = "Invalid email!"
        raise ValueError(msg)
    return email.lower()


def slugify(value: str, allow_unicode: bool = False, separator: Optional[str] = None) -> str:
    """Slugify.

    Convert to ASCII if ``allow_unicode`` is ``False``. Convert spaces or repeated
    dashes to single dashes. Remove characters that aren't alphanumerics,
    underscores, or hyphens. Convert to lowercase. Also strip leading and
    trailing whitespace, dashes, and underscores.

    Args:
        value: the string to slugify
        allow_unicode: allow unicode characters in slug. Defaults to ``False``.
        separator: by default a ``-`` is used to delimit word boundaries.
            Set this to configure something different.

    Returns:
        a slugified string of the value parameter
    """
    if not value.isascii():
        if allow_unicode:
            value = unicodedata.normalize("NFKC", value)
        else:
            value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = _SLUGIFY_STRIP_RE.sub("", value.lower())
    normalized = _SLUGIFY_HYPHEN_RE.sub("-", value).strip("-_")
    if separator is not None:
        return normalized.replace("-", separator)
    return normalized


@lru_cache(maxsize=1024)
def camelize(string: str) -> str:
    """Convert a string to camel case.

    Args:
        string (str): The string to convert.

    Returns:
        str: The converted string.
    """
    return "".join(word if index == 0 else word.capitalize() for index, word in enumerate(string.split("_")))

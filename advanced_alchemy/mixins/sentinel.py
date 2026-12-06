from typing import TYPE_CHECKING, Any, TypedDict

from sqlalchemy import Integer, insert_sentinel
from sqlalchemy.orm import Mapped, declared_attr, mapped_column
from typing_extensions import NotRequired

from advanced_alchemy.utils.deprecation import warn_deprecation

if TYPE_CHECKING:

    class SentinelKwargs(TypedDict):
        init: NotRequired[bool]


class _SentinelKwargs(TypedDict):
    init: NotRequired[bool]


def _create_sentinel_column(_cls: Any) -> Mapped[int]:
    return mapped_column(
        Integer,
        name="sa_orm_sentinel",
        insert_default=insert_sentinel().default,
        _omit_from_statements=True,
        insert_sentinel=True,
        use_existing_column=True,
        nullable=True,
        sort_order=3001,
    )


_create_sentinel_column.__annotations__.clear()


class SentinelMixin:
    """Mixin to add a sentinel column for SQLAlchemy models."""

    __abstract__ = True

    _sentinel = declared_attr(_create_sentinel_column)


def __getattr__(name: str) -> Any:
    if name == "SentinelKwargs":
        warn_deprecation(
            version="1.13.0",
            deprecated_name="advanced_alchemy.mixins.sentinel.SentinelKwargs",
            kind="import",
            removal_in="2.0.0",
            info="SentinelMixin no longer uses SentinelKwargs.",
        )
        return _SentinelKwargs
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)

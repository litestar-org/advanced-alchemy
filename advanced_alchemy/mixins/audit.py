import datetime as dt
from typing import Any

from sqlalchemy.orm import Mapped, mapped_column, validates

from advanced_alchemy.types import DateTimeUTC


def _created_at_column(*, index: bool = False) -> Any:
    return mapped_column(
        DateTimeUTC(timezone=True),
        default=lambda: dt.datetime.now(dt.timezone.utc),
        index=index,
        sort_order=3002,
    )


def _updated_at_column(*, index: bool = False) -> Any:
    return mapped_column(
        DateTimeUTC(timezone=True),
        default=lambda: dt.datetime.now(dt.timezone.utc),
        onupdate=lambda: dt.datetime.now(dt.timezone.utc),
        index=index,
        sort_order=3003,
    )


class AuditColumns:
    """Created/Updated At Fields Mixin."""

    created_at: Mapped[dt.datetime] = _created_at_column()
    """Date/time of instance creation."""
    updated_at: Mapped[dt.datetime] = _updated_at_column()
    """Date/time of instance last update."""

    @validates("created_at", "updated_at")
    def validate_tz_info(self, _: str, value: dt.datetime) -> dt.datetime:
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value


class AuditColumnsIndexed(AuditColumns):
    """Created/Updated At Fields Mixin with database indexes on both columns."""

    created_at: Mapped[dt.datetime] = _created_at_column(index=True)
    """Date/time of instance creation (indexed)."""
    updated_at: Mapped[dt.datetime] = _updated_at_column(index=True)
    """Date/time of instance last update (indexed)."""

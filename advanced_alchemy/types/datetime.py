import datetime as dt
from typing import Any, Optional

from sqlalchemy import DateTime, util
from sqlalchemy.dialects.mysql import DATETIME as MYSQL_DATETIME
from sqlalchemy.dialects.oracle import TIMESTAMP as ORA_TIMESTAMP
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

from advanced_alchemy.types._cache_key import _static_type_cache_key  # pyright: ignore[reportPrivateUsage]
from advanced_alchemy.utils.deprecation import warn_deprecation

__all__ = ("DateTimeUTC",)

_MAX_FSP = 6


def _validate_fsp_value(param_name: str, value: Any) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= _MAX_FSP):
        msg = f"'{param_name}' must be an integer between 0 and {_MAX_FSP}, got {value!r}"
        raise ValueError(msg)


class DateTimeUTC(TypeDecorator[dt.datetime]):
    """Timezone Aware DateTime.

    Ensure UTC is stored in the database and that TZ aware dates are returned for all dialects.

    Note:
        On MySQL/MariaDB and Oracle, omitting ``fsp`` currently compiles to a whole-second column
        type (``DATETIME`` on MySQL/MariaDB and ``DATE`` on Oracle) and emits a
        :class:`DeprecationWarning`. Pass ``fsp=6`` to preserve microsecond precision, or
        ``fsp=0`` to explicitly retain whole-second precision. In v2.0, ``fsp=6`` will become
        the default.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def __init__(
        self,
        *args: Any,
        fsp: Optional[int] = None,
        precision: Optional[int] = None,
        timezone: bool = True,
        **kwargs: Any,
    ) -> None:
        """Initialize the DateTimeUTC type.

        Args:
            *args: Positional arguments forwarded to :class:`sqlalchemy.types.TypeDecorator`.
            fsp: Fractional seconds precision (`0` to `6`) for MySQL/MariaDB and Oracle.
                Defaults to ``None`` in v1.x (emitting a :class:`DeprecationWarning` on
                MySQL/MariaDB and Oracle) and will default to ``6`` in v2.0.
            precision: Alias for ``fsp``.
            timezone: Whether the underlying column type is timezone-aware.
            **kwargs: Keyword arguments forwarded to :class:`sqlalchemy.types.TypeDecorator`.
        """
        _validate_fsp_value("fsp", fsp)
        _validate_fsp_value("precision", precision)
        if fsp is not None and precision is not None and fsp != precision:
            msg = "Cannot specify both 'fsp' and 'precision' with different values"
            raise ValueError(msg)
        self.fsp = fsp if fsp is not None else precision
        self.timezone = timezone
        super().__init__(*args, **kwargs)

    @util.non_memoized_property
    def _static_cache_key(self) -> Any:
        return _static_type_cache_key(self)

    def __repr__(self) -> str:
        parts = [f"timezone={self.timezone!r}"]
        if self.fsp is not None:
            parts.insert(0, f"fsp={self.fsp!r}")
        return f"{type(self).__name__}({', '.join(parts)})"

    @property
    def python_type(self) -> type[dt.datetime]:
        return dt.datetime

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        """Resolve the dialect-specific type descriptor.

        Args:
            dialect: Target SQLAlchemy dialect.

        Returns:
            Dialect-specific type descriptor.
        """
        if dialect.name in {"mysql", "mariadb", "oracle"}:
            if self.fsp is None:
                warn_deprecation(
                    version="1.13.0",
                    deprecated_name="DateTimeUTC() without an explicit 'fsp'",
                    kind="parameter",
                    removal_in="2.0.0",
                    alternative="DateTimeUTC(fsp=6)",
                    info=(
                        "Omitting 'fsp' compiles to a whole-second type on MySQL/MariaDB ('DATETIME') "
                        "and Oracle ('DATE'), which truncates fractional seconds. Pass 'fsp=6' to preserve "
                        "microsecond precision, or 'fsp=0' to explicitly keep whole-second precision and "
                        "silence this warning. In v2.0, 'fsp=6' will become the default."
                    ),
                    stacklevel=3,
                )
            elif self.fsp > 0:
                if dialect.name in {"mysql", "mariadb"}:
                    return dialect.type_descriptor(MYSQL_DATETIME(fsp=self.fsp, timezone=self.timezone))
                return dialect.type_descriptor(ORA_TIMESTAMP(timezone=self.timezone))
        return dialect.type_descriptor(DateTime(timezone=self.timezone))

    def process_bind_param(self, value: Optional[dt.datetime], dialect: Dialect) -> Optional[dt.datetime]:
        if value is None:
            return value
        if not value.tzinfo:
            msg = "tzinfo is required"
            raise TypeError(msg)
        return value.astimezone(dt.timezone.utc)

    def process_result_value(self, value: Optional[dt.datetime], dialect: Dialect) -> Optional[dt.datetime]:
        if value is None:
            return value
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.timezone.utc)
        return value

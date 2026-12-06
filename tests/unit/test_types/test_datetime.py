from __future__ import annotations

import datetime as dt
from typing import Any, cast

import pytest
from sqlalchemy.dialects import mysql, oracle, postgresql, sqlite
from sqlalchemy.dialects.mysql.mariadb import MariaDBDialect
from sqlalchemy.engine import Dialect

from advanced_alchemy.types import DateTimeUTC


def _dialect(module: Any) -> Dialect:
    """Instantiate a SQLAlchemy dialect module for unit testing."""
    factory: Any = module.dialect
    return cast("Dialect", factory())


def _mariadb_dialect() -> Dialect:
    """Instantiate a SQLAlchemy MariaDB dialect for unit testing."""
    factory: Any = MariaDBDialect
    return cast("Dialect", factory())


def test_python_type_and_cache_ok() -> None:
    instance = DateTimeUTC()
    assert instance.python_type is dt.datetime
    assert instance.cache_ok is True


def test_default_compilation_emits_deprecation_warning_on_mysql_and_oracle() -> None:
    t = DateTimeUTC()
    with pytest.deprecated_call(match="DateTimeUTC\\(\\) without an explicit 'fsp'"):
        assert t.compile(dialect=mysql.dialect()) == "DATETIME"
    with pytest.deprecated_call(match="DateTimeUTC\\(\\) without an explicit 'fsp'"):
        assert t.compile(dialect=_mariadb_dialect()) == "DATETIME"
    with pytest.deprecated_call(match="DateTimeUTC\\(\\) without an explicit 'fsp'"):
        assert t.compile(dialect=_dialect(oracle)) == "DATE"
    assert t.compile(dialect=_dialect(postgresql)) == "TIMESTAMP WITH TIME ZONE"
    assert t.compile(dialect=sqlite.dialect()) == "DATETIME"


def test_fsp_zero_preserves_legacy_ddl_without_warning(recwarn: pytest.WarningsRecorder) -> None:
    t = DateTimeUTC(fsp=0)
    assert t.compile(dialect=mysql.dialect()) == "DATETIME"
    assert t.compile(dialect=_mariadb_dialect()) == "DATETIME"
    assert t.compile(dialect=_dialect(oracle)) == "DATE"
    assert t.compile(dialect=_dialect(postgresql)) == "TIMESTAMP WITH TIME ZONE"
    assert t.compile(dialect=sqlite.dialect()) == "DATETIME"
    assert len(recwarn) == 0


def test_fsp_compilation(recwarn: pytest.WarningsRecorder) -> None:
    t = DateTimeUTC(fsp=6)
    assert t.compile(dialect=mysql.dialect()) == "DATETIME(6)"
    assert t.compile(dialect=_mariadb_dialect()) == "DATETIME(6)"
    assert t.compile(dialect=_dialect(oracle)) == "TIMESTAMP WITH TIME ZONE"
    assert t.compile(dialect=_dialect(postgresql)) == "TIMESTAMP WITH TIME ZONE"
    assert t.compile(dialect=sqlite.dialect()) == "DATETIME"
    assert len(recwarn) == 0


def test_precision_alias() -> None:
    t = DateTimeUTC(precision=3)
    assert t.fsp == 3
    assert t.compile(dialect=mysql.dialect()) == "DATETIME(3)"

    equal = DateTimeUTC(fsp=6, precision=6)
    assert equal.fsp == 6

    with pytest.raises(ValueError, match="Cannot specify both 'fsp' and 'precision'"):
        DateTimeUTC(fsp=6, precision=3)


def test_process_bind_param() -> None:
    t = DateTimeUTC(fsp=6)
    dialect = sqlite.dialect()

    assert t.process_bind_param(None, dialect) is None

    naive = dt.datetime(2026, 1, 1, 12, 0, 0, 123456)
    with pytest.raises(TypeError, match="tzinfo is required"):
        t.process_bind_param(naive, dialect)

    eastern = dt.timezone(dt.timedelta(hours=-5))
    aware = dt.datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=eastern)
    bound = t.process_bind_param(aware, dialect)
    assert bound is not None
    assert bound.tzinfo == dt.timezone.utc
    assert bound.hour == 17
    assert bound.microsecond == 123456


def test_process_result_value() -> None:
    t = DateTimeUTC(fsp=6)
    dialect = sqlite.dialect()

    assert t.process_result_value(None, dialect) is None

    naive = dt.datetime(2026, 1, 1, 12, 0, 0, 654321)
    res = t.process_result_value(naive, dialect)
    assert res is not None
    assert res.tzinfo == dt.timezone.utc
    assert res.microsecond == 654321

    already_aware = dt.datetime(2026, 1, 1, 12, 0, 0, 654321, tzinfo=dt.timezone.utc)
    res2 = t.process_result_value(already_aware, dialect)
    assert res2 == already_aware


def test_datetime_utc_fsp_compiles_to_mysql_datetime_precision() -> None:
    from sqlalchemy import Column, MetaData, Table
    from sqlalchemy.schema import CreateTable

    metadata = MetaData()
    table = Table("datetime_fsp_test", metadata, Column("created_at", DateTimeUTC(fsp=6)))

    ddl = str(CreateTable(table).compile(dialect=_dialect(mysql)))

    assert "created_at DATETIME(6)" in ddl
    assert table.c.created_at.type.fsp == 6


def test_datetime_utc_rejects_invalid_fsp() -> None:
    for value in (-1, 7, "6"):
        with pytest.raises(ValueError, match="fsp must be an integer between 0 and 6"):
            DateTimeUTC(fsp=value)  # type: ignore[arg-type]

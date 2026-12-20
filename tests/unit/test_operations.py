"""Tests for advanced_alchemy.operations module."""

from typing import Any, Optional

import pytest
from sqlalchemy import Column, Index, Integer, MetaData, String, Table, UniqueConstraint, func, text
from sqlalchemy.dialects import mssql, oracle, postgresql, sqlite
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.sql import visitors
from sqlalchemy.sql.compiler import SQLCompiler

from advanced_alchemy.operations import (
    MergeStatement,
    OnConflictUpsert,
    UpsertStrategy,
    _MergeMatchCondition,
    _MergeSourceColumn,
    resolve_upsert_strategy,
    validate_identifier,
)


@pytest.fixture
def sample_table() -> Table:
    """Create a sample table for testing."""
    metadata = MetaData()
    return Table(
        "test_table",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("key", String(50), nullable=False),
        Column("namespace", String(50), nullable=False),
        Column("value", String(255)),
    )


class TestOnConflictUpsert:
    """Test OnConflictUpsert operations."""

    def test_supports_native_upsert(self) -> None:
        """Test dialect support detection."""
        # Supported dialects
        assert OnConflictUpsert.supports_native_upsert("postgresql") is True
        assert OnConflictUpsert.supports_native_upsert("cockroachdb") is True
        assert OnConflictUpsert.supports_native_upsert("sqlite") is True
        assert OnConflictUpsert.supports_native_upsert("mysql") is True
        assert OnConflictUpsert.supports_native_upsert("mariadb") is True
        assert OnConflictUpsert.supports_native_upsert("duckdb") is True

        assert OnConflictUpsert.supports_native_upsert("oracle") is False
        assert OnConflictUpsert.supports_native_upsert("mssql") is False
        assert OnConflictUpsert.supports_native_upsert("spanner") is False
        assert OnConflictUpsert.supports_native_upsert("unknown") is False

    def test_create_postgresql_upsert(self, sample_table: Table) -> None:
        """Test PostgreSQL ON CONFLICT upsert generation."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}
        conflict_columns = ["key", "namespace"]

        upsert_stmt = OnConflictUpsert.create_upsert(
            table=sample_table,
            values=values,
            conflict_columns=conflict_columns,
            dialect_name="postgresql",
        )

        # Should return a PostgreSQL insert statement with ON CONFLICT
        # This is primarily testing that the method doesn't raise an exception
        # and returns the expected type
        assert upsert_stmt is not None
        assert hasattr(upsert_stmt, "on_conflict_do_update")

    def test_create_mysql_upsert(self, sample_table: Table) -> None:
        """Test MySQL ON DUPLICATE KEY UPDATE upsert generation."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}
        conflict_columns = ["key", "namespace"]

        upsert_stmt = OnConflictUpsert.create_upsert(
            table=sample_table,
            values=values,
            conflict_columns=conflict_columns,
            dialect_name="mysql",
        )

        # Should return a MySQL insert statement with ON DUPLICATE KEY UPDATE
        assert upsert_stmt is not None
        assert hasattr(upsert_stmt, "on_duplicate_key_update")

    def test_create_sqlite_upsert_compiles_on_conflict(self, sample_table: Table) -> None:
        """SQLite ON CONFLICT upsert compiles with target columns and updates existing rows."""
        dialect: Any = sqlite.dialect()  # type: ignore[no-untyped-call,unused-ignore]
        upsert_stmt = OnConflictUpsert.create_upsert(
            table=sample_table,
            values={"key": "test_key", "namespace": "test_ns", "value": "test_value"},
            conflict_columns=["key", "namespace"],
            update_columns=["value"],
            dialect_name="sqlite",
        )
        upsert_sql = str(upsert_stmt.compile(dialect=dialect))
        assert 'ON CONFLICT ("key", namespace)' in upsert_sql
        assert "DO UPDATE SET value = excluded.value" in upsert_sql

    def test_create_duckdb_upsert(self, sample_table: Table) -> None:
        """Test DuckDB ON CONFLICT upsert generation."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}
        conflict_columns = ["key", "namespace"]

        upsert_stmt = OnConflictUpsert.create_upsert(
            table=sample_table,
            values=values,
            conflict_columns=conflict_columns,
            dialect_name="duckdb",
        )

        # Should return a PostgreSQL-style insert statement with ON CONFLICT (DuckDB uses PostgreSQL syntax)
        assert upsert_stmt is not None
        assert hasattr(upsert_stmt, "on_conflict_do_update")

    def test_create_upsert_unsupported_dialect(self, sample_table: Table) -> None:
        """Test that unsupported dialects raise NotImplementedError."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}
        conflict_columns = ["key", "namespace"]

        with pytest.raises(NotImplementedError, match="Native upsert not supported for dialect 'oracle'"):
            OnConflictUpsert.create_upsert(
                table=sample_table,
                values=values,
                conflict_columns=conflict_columns,
                dialect_name="oracle",
            )

    def test_create_merge_upsert(self, sample_table: Table) -> None:
        """Test MERGE-based upsert generation."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}
        conflict_columns = ["key", "namespace"]

        # Test default (non-Oracle) MERGE
        merge_stmt, additional_params = OnConflictUpsert.create_merge_upsert(
            table=sample_table,
            values=values,
            conflict_columns=conflict_columns,
        )

        assert isinstance(merge_stmt, MergeStatement)
        assert merge_stmt.table == sample_table
        # Default dialect (None) uses PostgreSQL format with %(key)s notation
        assert "%(key)s" in str(merge_stmt.source) or ":key" in str(
            merge_stmt.source
        )  # Check for parameter placeholder
        assert "FROM DUAL" not in str(merge_stmt.source)  # Should not have FROM DUAL by default
        assert additional_params == {}  # No additional params for non-Oracle

        # Test Oracle-specific MERGE
        oracle_merge_stmt, oracle_additional_params = OnConflictUpsert.create_merge_upsert(
            table=sample_table,
            values=values,
            conflict_columns=conflict_columns,
            dialect_name="oracle",
        )

        assert isinstance(oracle_merge_stmt, MergeStatement)
        assert oracle_merge_stmt.table == sample_table
        assert ":key" in str(oracle_merge_stmt.source)  # Check for parameter placeholder
        assert "FROM DUAL" in str(oracle_merge_stmt.source)  # Oracle should have FROM DUAL
        # Additional params should be empty for tables without UUID primary keys
        assert isinstance(oracle_additional_params, dict)
        assert "SELECT" in str(merge_stmt.source)


class TestMergeStatement:
    """Test MergeStatement compilation."""

    def test_merge_statement_creation(self, sample_table: Table) -> None:
        """Test basic MergeStatement creation."""
        from sqlalchemy import bindparam, text

        source = "SELECT 'key1' as key, 'ns1' as namespace, 'value1' as value"
        on_condition = text("tgt.key = src.key AND tgt.namespace = src.namespace")
        when_matched_update: dict[str, Any] = {"value": bindparam("value")}
        when_not_matched_insert: dict[str, Any] = {
            "key": bindparam("key"),
            "namespace": bindparam("namespace"),
            "value": bindparam("value"),
        }

        merge_stmt = MergeStatement(
            table=sample_table,
            source=source,
            on_condition=on_condition,
            when_matched_update=when_matched_update,
            when_not_matched_insert=when_not_matched_insert,
        )

        assert merge_stmt.table == sample_table
        assert merge_stmt.source == source
        assert merge_stmt.on_condition == on_condition
        assert merge_stmt.when_matched_update == when_matched_update
        assert merge_stmt.when_not_matched_insert == when_not_matched_insert

    def test_compile_merge_default_raises_error(self, sample_table: Table) -> None:
        """Test that default compiler raises NotImplementedError."""
        from sqlalchemy import text

        from advanced_alchemy.operations import compile_merge_default

        merge_stmt = MergeStatement(
            table=sample_table,
            source="SELECT 1",
            on_condition=text("1=1"),
        )

        # Create a mock compiler for an unsupported dialect
        class MockDialect:
            name = "unsupported"

        class MockCompiler:
            dialect = MockDialect()

        compiler = MockCompiler()

        with pytest.raises(NotImplementedError, match="MERGE statement not supported for dialect 'unsupported'"):
            compile_merge_default(merge_stmt, compiler)  # type: ignore[arg-type]  # pyright: ignore

    def test_merge_statement_dml_and_cache_flags(self, sample_table: Table) -> None:
        assert MergeStatement.is_dml is True
        assert MergeStatement.inherit_cache is False
        stmt = MergeStatement(table=sample_table, source="SELECT 1", on_condition=text("1 = 1"))
        assert stmt._returning == ()
        assert stmt._return_defaults is False
        assert stmt._all_selected_columns == ()
        routed = stmt.execution_options(bind_group="writer_b")
        assert isinstance(routed, MergeStatement)
        assert routed is not stmt
        assert routed.get_execution_options().get("bind_group") == "writer_b"
        assert stmt.get_execution_options().get("bind_group") is None

    @pytest.mark.parametrize("dialect_module", [postgresql, oracle, mssql])
    def test_merge_statement_effective_returning_is_empty(self, sample_table: Table, dialect_module: Any) -> None:
        stmt = MergeStatement(
            table=sample_table,
            source="SELECT 1 AS id, 'k' AS key",
            on_condition=text("target.id = src.id"),
        )
        compiled = stmt.compile(dialect=dialect_module.dialect())
        assert isinstance(compiled, SQLCompiler)
        assert compiled.effective_returning == []

    def test_merge_helper_elements_traverse_and_clone(self) -> None:
        source_col = _MergeSourceColumn("display_name", String(50))
        match_cond = _MergeMatchCondition(["key", "namespace"])

        visited: list[Any] = []
        visitors.traverse(source_col, {}, {})
        visitors.traverse(match_cond, {}, {})

        def _record(element: Any, **kw: Any) -> Optional[Any]:
            _ = kw
            visited.append(element)
            return None

        cloned_col = visitors.replacement_traverse(source_col, {}, _record)
        cloned_cond = visitors.replacement_traverse(match_cond, {}, _record)

        assert isinstance(cloned_col, _MergeSourceColumn)
        assert cloned_col.column_name == "display_name"
        assert isinstance(cloned_col.type, String)
        assert cloned_col.type.length == 50
        assert isinstance(cloned_cond, _MergeMatchCondition)
        assert cloned_cond.match_columns == ("key", "namespace")
        assert source_col in visited
        assert match_cond in visited
        assert source_col._generate_cache_key() is not None
        assert match_cond._generate_cache_key() is not None
        assert source_col._generate_cache_key() != _MergeSourceColumn("other_name", String(50))._generate_cache_key()
        assert match_cond._generate_cache_key() != _MergeMatchCondition(["key"])._generate_cache_key()


class TestMSSQLMergeCompile:
    """Tests for the MSSQL MergeStatement compile path."""

    def test_mssql_compile_emits_using_values_source_without_unused_output(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
        ]
        stmt = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="mssql",
        )
        compiled = str(stmt.compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        upper = compiled.upper()
        assert "MERGE INTO TEST_TABLE AS TGT" in upper
        assert "HOLDLOCK" not in upper
        assert "OUTPUT INSERTED" not in upper
        assert "USING (VALUES" in upper
        assert "AS SRC(" in upper
        assert "WHEN MATCHED THEN UPDATE SET" in upper
        assert "WHEN NOT MATCHED THEN INSERT" in upper
        assert compiled.rstrip().endswith(";")

    def test_mssql_compile_trailing_semicolon_is_mandatory(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        stmt = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="mssql",
        )
        compiled = str(stmt.compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        assert compiled.rstrip().endswith(";")

    def test_mssql_compile_on_clause_uses_conflict_columns(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        stmt = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="mssql",
        )
        compiled = str(stmt.compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        upper = compiled.upper()
        assert "TGT.[KEY] = SRC.[KEY]" in upper
        assert "TGT.NAMESPACE = SRC.NAMESPACE" in upper

    def test_mssql_compile_qualifies_schema_without_serializable_hint(self) -> None:
        table = Table(
            "Order",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("key", String(50), unique=True),
            schema="tenant",
        )
        stmt = OnConflictUpsert.create_merge_many(
            table=table,
            rows=[{"id": 1, "key": "k1"}],
            conflict_columns=["key"],
            dialect_name="mssql",
        )

        compiled = str(stmt.compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]

        assert "MERGE INTO tenant.[Order] AS tgt" in compiled


class TestBulkUpsertSafety:
    """Cross-dialect correctness gates for native bulk dispatch."""

    def test_default_update_columns_never_mutate_primary_key(self, sample_table: Table) -> None:
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=[{"id": 1, "key": "k1", "namespace": "ns", "value": "v1"}],
            conflict_columns=["key", "namespace"],
            dialect_name="postgresql",
        )
        compiled = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        update_clause = compiled.upper().split(" DO UPDATE SET ", maxsplit=1)[1]

        assert "ID =" not in update_clause
        assert "KEY =" not in update_clause
        assert "NAMESPACE =" not in update_clause

    def test_mysql_falls_back_when_conflict_target_is_ambiguous(self) -> None:
        table = Table(
            "accounts",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("email", String(255), unique=True),
        )

        strategy = resolve_upsert_strategy(table, ("email",), "mysql")

        assert strategy.kind == "fallback"

    def test_deferrable_unique_constraint_does_not_use_on_conflict(self) -> None:
        table = Table(
            "accounts",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("email", String(255)),
            UniqueConstraint("email", deferrable=True),
        )

        strategy = resolve_upsert_strategy(table, ("email",), "postgresql")

        assert strategy.kind == "fallback"

    def test_partial_unique_index_does_not_use_native_upsert(self) -> None:
        table = Table(
            "accounts",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("email", String(255)),
            Column("active", Integer),
        )
        Index("uq_active_email", table.c.email, unique=True, postgresql_where=text("active = 1"))

        strategy = resolve_upsert_strategy(table, ("email",), "postgresql")

        assert strategy.kind == "fallback"

    def test_expression_unique_index_does_not_use_native_upsert(self) -> None:
        table = Table(
            "accounts",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("email", String(255)),
        )
        Index("uq_lower_email", func.lower(table.c.email), unique=True)

        strategy = resolve_upsert_strategy(table, ("email",), "postgresql")

        assert strategy.kind == "fallback"


class TestIdentifierValidation:
    """Test identifier validation security feature."""

    def test_valid_identifiers(self) -> None:
        """Test that valid identifiers pass validation."""
        assert validate_identifier("user_id") == "user_id"
        assert validate_identifier("users_table", "table") == "users_table"
        assert validate_identifier("created_at", "column") == "created_at"
        assert validate_identifier("_private_field") == "_private_field"
        assert validate_identifier("table123") == "table123"

    def test_empty_identifier(self) -> None:
        """Test that empty identifiers are rejected."""
        with pytest.raises(ValueError, match="Empty identifier name"):
            validate_identifier("")

    def test_invalid_characters(self) -> None:
        """Test that identifiers with invalid characters are rejected."""
        invalid_names = [
            "user-id",  # hyphen
            "user.id",  # dot
            "user id",  # space
            "123user",  # starts with number
            "user;",  # semicolon
            "user'",  # quote
            "user`",  # backtick
            "drop table users; --",  # SQL injection attempt
        ]

        for name in invalid_names:
            with pytest.raises(ValueError, match=r"Invalid.*Only alphanumeric"):
                validate_identifier(name)

    def test_sql_keywords_allowed(self) -> None:
        """Test that SQL keywords are allowed as identifiers."""
        # SQL keywords should be allowed since they can be quoted in SQL
        keywords = ["select", "SELECT", "insert", "UPDATE", "delete", "DROP", "create", "ALTER", "truncate"]

        for keyword in keywords:
            # Should not raise an error
            assert validate_identifier(keyword) == keyword
            assert validate_identifier(keyword.lower()) == keyword.lower()
            assert validate_identifier(keyword.upper()) == keyword.upper()

    def test_identifier_type_in_error(self) -> None:
        """Test that identifier type appears in error messages."""
        with pytest.raises(ValueError, match="Empty column name"):
            validate_identifier("", "column")

        with pytest.raises(ValueError, match="Invalid table name"):
            validate_identifier("123invalid", "table")

    def test_upsert_with_validation(self, sample_table: Table) -> None:
        """Test that create_upsert validates identifiers when requested."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}

        # Should work with validation enabled for valid identifiers
        upsert_stmt = OnConflictUpsert.create_upsert(
            table=sample_table,
            values=values,
            conflict_columns=["key", "namespace"],
            update_columns=["value"],
            dialect_name="postgresql",
            validate_identifiers=True,
        )
        assert upsert_stmt is not None

    def test_merge_with_validation(self, sample_table: Table) -> None:
        """Test that create_merge_upsert validates identifiers when requested."""
        values = {"key": "test_key", "namespace": "test_ns", "value": "test_value"}

        # Should work with validation enabled for valid identifiers
        merge_stmt, _ = OnConflictUpsert.create_merge_upsert(
            table=sample_table,
            values=values,
            conflict_columns=["key", "namespace"],
            update_columns=["value"],
            dialect_name="oracle",
            validate_identifiers=True,
        )
        assert merge_stmt is not None


class TestStoreIntegration:
    """Test that the store can use the new operations."""

    def test_store_imports_operations(self) -> None:
        """Test that store successfully imports new operations."""
        from advanced_alchemy.extensions.litestar.store import SQLAlchemyStore
        from advanced_alchemy.operations import MergeStatement, OnConflictUpsert

        # This test passes if no import errors occur
        assert OnConflictUpsert is not None
        assert MergeStatement is not None
        assert SQLAlchemyStore is not None


class TestCreateUpsertMany:
    """Tests for OnConflictUpsert.create_upsert_many."""

    def test_empty_rows_raises(self, sample_table: Table) -> None:
        with pytest.raises(ValueError, match="rows must not be empty"):
            OnConflictUpsert.create_upsert_many(
                table=sample_table,
                rows=[],
                conflict_columns=["key", "namespace"],
                dialect_name="postgresql",
            )

    def test_heterogeneous_keys_raises(self, sample_table: Table) -> None:
        rows = [
            {"key": "a", "namespace": "ns", "value": "v1"},
            {"key": "b", "namespace": "ns"},
        ]
        with pytest.raises(ValueError, match="same keys"):
            OnConflictUpsert.create_upsert_many(
                table=sample_table,
                rows=rows,
                conflict_columns=["key", "namespace"],
                dialect_name="postgresql",
            )

    def test_postgresql_compiles_to_single_insert_with_multiple_values(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
            {"key": "k3", "namespace": "ns", "value": "v3"},
        ]
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="postgresql",
        )
        compiled = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        assert "INSERT INTO" in compiled.upper()
        assert "ON CONFLICT" in compiled.upper()
        assert compiled.upper().count("VALUES") == 1
        assert compiled.count("(") >= 3

    def test_cockroachdb_compiles(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="cockroachdb",
        )
        assert hasattr(stmt, "on_conflict_do_update")

    def test_sqlite_compiles(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
        ]
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="sqlite",
        )
        compiled = str(stmt.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        assert "ON CONFLICT" in compiled.upper()

    def test_duckdb_compiles(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="duckdb",
        )
        assert stmt is not None
        assert hasattr(stmt, "on_conflict_do_update")

    def test_mysql_compiles_with_on_duplicate_key_update(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
        ]
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="mysql",
        )
        assert hasattr(stmt, "on_duplicate_key_update")

    def test_mariadb_compiles_with_on_duplicate_key_update(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="mariadb",
        )
        assert hasattr(stmt, "on_duplicate_key_update")

    def test_unsupported_dialect_raises(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        with pytest.raises(NotImplementedError, match="oracle"):
            OnConflictUpsert.create_upsert_many(
                table=sample_table,
                rows=rows,
                conflict_columns=["key", "namespace"],
                dialect_name="oracle",
            )

    def test_single_row_equivalence_to_create_upsert(self, sample_table: Table) -> None:
        row = {"key": "k1", "namespace": "ns", "value": "v1"}
        single = OnConflictUpsert.create_upsert(
            table=sample_table,
            values=row,
            conflict_columns=["key", "namespace"],
            dialect_name="postgresql",
        )
        bulk_stmt = OnConflictUpsert.create_upsert_many(
            table=sample_table,
            rows=[row],
            conflict_columns=["key", "namespace"],
            dialect_name="postgresql",
        )
        single_sql = str(single.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        bulk_sql = str(bulk_stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))  # type: ignore[no-untyped-call]
        assert single_sql.split(" RETURNING ", maxsplit=1)[0] == bulk_sql.split(" RETURNING ", maxsplit=1)[0]

    def test_validate_identifiers_rejects_bad_column_in_bulk(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        with pytest.raises(ValueError, match="Invalid"):
            OnConflictUpsert.create_upsert_many(
                table=sample_table,
                rows=rows,
                conflict_columns=["key; --"],
                dialect_name="postgresql",
                validate_identifiers=True,
            )


class TestCreateMergeMany:
    """Tests for OnConflictUpsert.create_merge_many."""

    def test_empty_rows_raises(self, sample_table: Table) -> None:
        with pytest.raises(ValueError, match="rows must not be empty"):
            OnConflictUpsert.create_merge_many(
                table=sample_table,
                rows=[],
                conflict_columns=["key", "namespace"],
                dialect_name="oracle",
            )

    def test_heterogeneous_keys_raises(self, sample_table: Table) -> None:
        rows = [
            {"key": "a", "namespace": "ns", "value": "v1"},
            {"key": "b", "namespace": "ns"},
        ]
        with pytest.raises(ValueError, match="same keys"):
            OnConflictUpsert.create_merge_many(
                table=sample_table,
                rows=rows,
                conflict_columns=["key", "namespace"],
                dialect_name="oracle",
            )

    def test_oracle_returns_single_merge_with_union_all_source(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
            {"key": "k3", "namespace": "ns", "value": "v3"},
        ]
        result = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="oracle",
        )
        assert isinstance(result, MergeStatement)
        source_repr = str(result.source)
        assert "UNION ALL" in source_repr.upper()
        assert "FROM DUAL" in source_repr.upper()

    def test_postgresql_returns_single_merge_with_union_all_source(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
        ]
        result = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="postgresql",
        )
        assert isinstance(result, MergeStatement)
        source_repr = str(result.source)
        assert "UNION ALL" in source_repr.upper()
        assert "FROM DUAL" not in source_repr.upper()

    def test_mssql_returns_merge_with_values_source_clause(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
        ]
        result = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=rows,
            conflict_columns=["key", "namespace"],
            dialect_name="mssql",
        )
        assert isinstance(result, MergeStatement)
        compiled_source = str(result.source.compile(dialect=mssql.dialect()))  # type: ignore[union-attr,no-untyped-call]
        assert "VALUES" in compiled_source.upper()
        assert "AS SRC" in compiled_source.upper()

    def test_unsupported_dialect_raises(self, sample_table: Table) -> None:
        rows = [
            {"key": "k1", "namespace": "ns", "value": "v1"},
            {"key": "k2", "namespace": "ns", "value": "v2"},
        ]
        with pytest.raises(NotImplementedError, match="Native bulk MERGE not supported for dialect 'mysql'"):
            OnConflictUpsert.create_merge_many(
                table=sample_table,
                rows=rows,
                conflict_columns=["key", "namespace"],
                dialect_name="mysql",
            )

    def test_validate_identifiers_propagates_to_bulk_merge(self, sample_table: Table) -> None:
        rows = [{"key": "k1", "namespace": "ns", "value": "v1"}]
        with pytest.raises(ValueError, match="Invalid"):
            OnConflictUpsert.create_merge_many(
                table=sample_table,
                rows=rows,
                conflict_columns=["bad-col"],
                dialect_name="oracle",
                validate_identifiers=True,
            )

    def test_single_row_oracle_equivalence_keys(self, sample_table: Table) -> None:
        row = {"key": "k1", "namespace": "ns", "value": "v1"}
        single_stmt, single_params = OnConflictUpsert.create_merge_upsert(
            table=sample_table,
            values=row,
            conflict_columns=["key", "namespace"],
            dialect_name="oracle",
        )
        bulk_result = OnConflictUpsert.create_merge_many(
            table=sample_table,
            rows=[row],
            conflict_columns=["key", "namespace"],
            dialect_name="oracle",
        )
        assert isinstance(bulk_result, MergeStatement)
        assert set(bulk_result.when_not_matched_insert.keys()) == set(single_stmt.when_not_matched_insert.keys())
        assert set(bulk_result.when_matched_update.keys()) == set(single_stmt.when_matched_update.keys())
        assert isinstance(single_params, dict)


@pytest.fixture
def composite_pk_table() -> Table:
    """Table with composite PK + UniqueConstraint + unique Index for resolver tests."""
    metadata = MetaData()
    return Table(
        "users_v2",
        metadata,
        Column("tenant_id", Integer, primary_key=True),
        Column("user_id", Integer, primary_key=True),
        Column("email", String(255), nullable=False),
        Column("external_ref", String(64), nullable=False),
        Column("display_name", String(120)),
        UniqueConstraint("email", name="uq_users_email"),
        Index("ux_users_external_ref", "external_ref", unique=True),
        Index("ix_users_display_name", "display_name", unique=False),
    )


class TestResolveUpsertStrategy:
    """Tests for resolve_upsert_strategy."""

    def test_pk_exact_match_on_conflict_dialect(self, sample_table: Table) -> None:
        strategy = resolve_upsert_strategy(sample_table, ("id",), "postgresql")
        assert strategy.kind == "on_conflict"
        assert strategy.supports_returning is True
        assert strategy.conflict_columns == ("id",)
        assert strategy.dialect_name == "postgresql"

    def test_pk_superset_match_preserves_match_semantics_with_fallback(self, composite_pk_table: Table) -> None:
        strategy = resolve_upsert_strategy(composite_pk_table, ("tenant_id", "user_id", "email"), "postgresql")
        assert strategy.kind == "fallback"
        assert set(strategy.conflict_columns) == {"tenant_id", "user_id", "email"}

    def test_composite_pk_exact_match(self, composite_pk_table: Table) -> None:
        strategy = resolve_upsert_strategy(composite_pk_table, ("tenant_id", "user_id"), "postgresql")
        assert strategy.kind == "on_conflict"
        assert set(strategy.conflict_columns) == {"tenant_id", "user_id"}

    def test_unique_constraint_match(self, composite_pk_table: Table) -> None:
        strategy = resolve_upsert_strategy(composite_pk_table, ("email",), "postgresql")
        assert strategy.kind == "on_conflict"
        assert strategy.conflict_columns == ("email",)

    def test_unique_index_match(self, composite_pk_table: Table) -> None:
        strategy = resolve_upsert_strategy(composite_pk_table, ("external_ref",), "postgresql")
        assert strategy.kind == "on_conflict"
        assert strategy.conflict_columns == ("external_ref",)

    def test_non_unique_field_falls_back(self, composite_pk_table: Table) -> None:
        strategy = resolve_upsert_strategy(composite_pk_table, ("display_name",), "postgresql")
        assert strategy.kind == "fallback"
        assert strategy.supports_returning is False

    def test_non_existent_column_falls_back(self, sample_table: Table) -> None:
        strategy = resolve_upsert_strategy(sample_table, ("missing_col",), "postgresql")
        assert strategy.kind == "fallback"
        assert strategy.supports_returning is False

    def test_empty_match_fields_raises(self, sample_table: Table) -> None:
        with pytest.raises(ValueError, match="must not be empty"):
            resolve_upsert_strategy(sample_table, (), "postgresql")

    def test_match_fields_order_independent_cache(self, composite_pk_table: Table) -> None:
        first = resolve_upsert_strategy(composite_pk_table, ("tenant_id", "user_id"), "postgresql")
        second = resolve_upsert_strategy(composite_pk_table, ("user_id", "tenant_id"), "postgresql")
        assert first == second

    def test_cache_returns_same_instance(self, sample_table: Table) -> None:
        first = resolve_upsert_strategy(sample_table, ("id",), "postgresql")
        second = resolve_upsert_strategy(sample_table, ("id",), "postgresql")
        assert first is second

    def test_dialect_keyword_argument(self, sample_table: Table) -> None:
        strategy = resolve_upsert_strategy(sample_table, ("id",), dialect="postgresql")

        assert strategy.kind == "on_conflict"

    @pytest.mark.parametrize(
        ("dialect", "expected_kind", "expected_returning"),
        [
            ("postgresql", "on_conflict", True),
            ("cockroachdb", "on_conflict", True),
            ("sqlite", "on_conflict", True),
            ("duckdb", "on_conflict", True),
            ("mysql", "on_conflict", False),
            ("mariadb", "on_conflict", False),
            ("oracle", "merge", False),
            ("mssql", "merge", False),
            ("spanner", "insert_or_update", True),
            ("spanner+spanner", "insert_or_update", True),
        ],
    )
    def test_dialect_to_kind_mapping(
        self,
        sample_table: Table,
        dialect: str,
        expected_kind: str,
        expected_returning: bool,
    ) -> None:
        strategy = resolve_upsert_strategy(sample_table, ("id",), dialect)
        assert strategy.kind == expected_kind
        assert strategy.supports_returning is expected_returning
        assert strategy.dialect_name == dialect

    def test_spanner_insert_or_update_only_matches_primary_key(self, composite_pk_table: Table) -> None:
        strategy = resolve_upsert_strategy(composite_pk_table, ("email",), "spanner+spanner")

        assert strategy.kind == "fallback"
        assert strategy.conflict_columns == ("email",)

    def test_runtime_dialect_returning_capability_is_respected(self, sample_table: Table) -> None:
        class _DialectWithoutInsertReturning(DefaultDialect):
            name = "sqlite"
            insert_returning = False

        strategy = resolve_upsert_strategy(sample_table, ("id",), _DialectWithoutInsertReturning())

        assert strategy.kind == "on_conflict"
        assert strategy.supports_returning is False

    def test_spanner_insert_or_update_uses_sqlalchemy_insert_with_returning(self, sample_table: Table) -> None:
        spanner_module = pytest.importorskip("google.cloud.sqlalchemy_spanner.sqlalchemy_spanner")
        statement = OnConflictUpsert.create_insert_or_update_many(
            table=sample_table,
            rows=[{"id": 1, "key": "key", "namespace": "ns", "value": "value"}],
        ).returning(sample_table)

        compiled = str(statement.compile(dialect=spanner_module.SpannerDialect()))

        assert compiled.startswith("INSERT OR UPDATE INTO test_table")
        assert "THEN RETURN" in compiled

    def test_unknown_dialect_falls_back(self, sample_table: Table) -> None:
        strategy = resolve_upsert_strategy(sample_table, ("id",), "snowflake")
        assert strategy.kind == "fallback"
        assert strategy.supports_returning is False

    def test_upsert_strategy_is_named_tuple_like(self, sample_table: Table) -> None:
        strategy = resolve_upsert_strategy(sample_table, ("id",), "postgresql")
        assert isinstance(strategy, UpsertStrategy)
        assert hasattr(strategy, "kind")
        assert hasattr(strategy, "supports_returning")
        assert hasattr(strategy, "conflict_columns")
        assert hasattr(strategy, "dialect_name")

    def test_cockroachdb_merge_raises_not_implemented(self, sample_table: Table) -> None:
        with pytest.raises(NotImplementedError, match="cockroachdb"):
            OnConflictUpsert.create_merge_upsert(
                table=sample_table,
                values={"id": 1, "key": "k", "namespace": "ns", "value": "v"},
                conflict_columns=["key", "namespace"],
                dialect_name="cockroachdb",
            )
        with pytest.raises(NotImplementedError, match="cockroachdb"):
            OnConflictUpsert.create_merge_many(
                table=sample_table,
                rows=[{"id": 1, "key": "k", "namespace": "ns", "value": "v"}],
                conflict_columns=["key", "namespace"],
                dialect_name="cockroachdb",
            )


def test_operations_mssql_merge_upsert_mysql_reserved_cols_sqlite_and_pk_defaults() -> None:
    """Verify MSSQL create_merge_upsert, unsupported dialect rejection, MySQL self/inserted cols, SQLite insert, and _apply_pk_defaults."""
    from sqlalchemy import Column, Integer, MetaData, String, Table
    from sqlalchemy.dialects import mssql, mysql

    from advanced_alchemy.operations import _apply_pk_defaults  # pyright: ignore[reportPrivateUsage]

    metadata = MetaData()
    tbl = Table(
        "ops_hardening",
        metadata,
        Column("db_id", Integer, primary_key=True, key="pk_key", default=lambda: 42),
        Column("self", String(20)),
        Column("inserted", String(20)),
    )

    # 1. _apply_pk_defaults uses pk_col.key
    rows = _apply_pk_defaults(tbl, [{"self": "a", "inserted": "b"}])
    assert rows == [{"self": "a", "inserted": "b", "pk_key": 42}]
    rows_existing = _apply_pk_defaults(tbl, [{"pk_key": 7, "self": "a", "inserted": "b"}])
    assert rows_existing == [{"pk_key": 7, "self": "a", "inserted": "b"}]

    # 2. MSSQL create_merge_upsert emits valid T-SQL VALUES MERGE (zero pyformat %(...)s)
    mssql_stmt, mssql_params = OnConflictUpsert.create_merge_upsert(
        table=tbl,
        values={"pk_key": 1, "self": "a", "inserted": "b"},
        conflict_columns=["pk_key"],
        update_columns=["self", "inserted"],
        dialect_name="mssql",
    )
    mssql_sql = str(mssql_stmt.compile(dialect=mssql.dialect()))  # type: ignore[no-untyped-call]
    assert "MERGE INTO" in mssql_sql
    assert "VALUES (" in mssql_sql
    assert "%(" not in mssql_sql
    assert mssql_params == {}

    # Unsupported explicit dialects raise NotImplementedError
    for bad_dialect in ("sqlite", "mysql", "mariadb", "cockroachdb"):
        with pytest.raises(NotImplementedError):
            OnConflictUpsert.create_merge_upsert(
                table=tbl,
                values={"pk_key": 1, "self": "a", "inserted": "b"},
                conflict_columns=["pk_key"],
                dialect_name=bad_dialect,
            )

    # 3. MySQL positional updates allow columns named 'self' and 'inserted'
    mysql_single = OnConflictUpsert.create_upsert(
        table=tbl,
        values={"pk_key": 1, "self": "a", "inserted": "b"},
        conflict_columns=["pk_key"],
        update_columns=["self", "inserted"],
        dialect_name="mysql",
    )
    mysql_many = OnConflictUpsert.create_upsert_many(
        table=tbl,
        rows=[{"pk_key": 1, "self": "a", "inserted": "b"}],
        conflict_columns=["pk_key"],
        update_columns=["self", "inserted"],
        dialect_name="mysql",
    )
    assert "ON DUPLICATE KEY UPDATE" in str(mysql_single.compile(dialect=mysql.dialect()))
    assert "ON DUPLICATE KEY UPDATE" in str(mysql_many.compile(dialect=mysql.dialect()))

    # 4. SQLite uses sqlalchemy.dialects.sqlite.Insert
    sqlite_single = OnConflictUpsert.create_upsert(
        table=tbl,
        values={"pk_key": 1, "self": "a", "inserted": "b"},
        conflict_columns=["pk_key"],
        update_columns=["self"],
        dialect_name="sqlite",
    )
    sqlite_many = OnConflictUpsert.create_upsert_many(
        table=tbl,
        rows=[{"pk_key": 1, "self": "a", "inserted": "b"}],
        conflict_columns=["pk_key"],
        update_columns=["self"],
        dialect_name="sqlite",
    )
    assert type(sqlite_single).__module__.startswith("sqlalchemy.dialects.sqlite")
    assert type(sqlite_many).__module__.startswith("sqlalchemy.dialects.sqlite")

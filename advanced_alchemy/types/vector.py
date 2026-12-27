"""Dialect-aware ``Vector`` column type.

Provides a single user-facing :class:`Vector` class that resolves to the most
appropriate backend representation per dialect:

- Oracle 23ai → ``sqlalchemy.dialects.oracle.VECTOR(dim, storage_format)``
- PostgreSQL / CockroachDB → ``pgvector.sqlalchemy.Vector(dim)`` when
  ``pgvector`` is importable, otherwise the cross-dialect JSON fallback.
- DuckDB → native ``FLOAT[dim]`` fixed-size array (or ``FLOAT[]`` when ``dim``
  is ``None``).
- All other dialects → ``sqlalchemy.types.JSON`` round-trip as a JSON array.

The pattern mirrors :class:`advanced_alchemy.types.guid.GUID`: one
``TypeDecorator`` with a single constructor, and ``load_dialect_impl`` selects
the backend impl at DDL/compile time. Backend libraries are imported lazily
inside ``load_dialect_impl`` so ``from advanced_alchemy.types import Vector``
never requires ``pgvector`` or ``oracledb`` to be installed.
"""

from typing import TYPE_CHECKING, Any, Optional
from typing import cast as type_cast

from sqlalchemy import Float, cast, literal, util
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.sql.visitors import InternalTraversal
from sqlalchemy.types import JSON, TypeDecorator, TypeEngine, UserDefinedType

from advanced_alchemy.types._cache_key import _static_type_cache_key  # pyright: ignore[reportPrivateUsage]
from advanced_alchemy.utils.serialization import decode_json

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.sql.compiler import SQLCompiler

__all__ = ("Vector",)

_PGVECTOR_OPERATORS = {"cosine": "<=>", "l2": "<->", "l1": "<+>", "inner_product": "<#>"}
_ORACLE_METRICS = {"cosine": "COSINE", "l2": "EUCLIDEAN", "l1": "MANHATTAN", "inner_product": "DOT"}
_DUCKDB_METRICS = {
    "cosine": "cosine_distance",
    "l2": "distance",
    "inner_product": "negative_inner_product",
}


class Vector(TypeDecorator[list[float]]):
    """Dialect-aware vector column.

    Args:
        dim: The vector dimension. Pass ``None`` for an unbounded vector where
            supported by the target backend (e.g. DuckDB ``FLOAT[]``).
        storage_format: Oracle 23ai storage format name (matched against
            :class:`sqlalchemy.dialects.oracle.VectorStorageFormat`).
            Defaults to ``"FLOAT32"``. Ignored on non-Oracle backends.
    """

    impl = JSON
    cache_ok = True

    def __init__(self, dim: Optional[int] = None, *, storage_format: str = "FLOAT32") -> None:
        if dim is not None and (isinstance(dim, bool) or dim <= 0):
            msg = f"Vector dimension must be a positive integer or None, got {dim!r}"
            raise ValueError(msg)
        super().__init__()
        self.dim = dim
        self.storage_format = storage_format

    @util.non_memoized_property
    def _static_cache_key(self) -> Any:
        return _static_type_cache_key(self)

    @property
    def python_type(self) -> type[list[float]]:
        return list

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "oracle":
            from sqlalchemy.dialects.oracle import VECTOR, VectorStorageFormat

            fmt = VectorStorageFormat[self.storage_format]
            return dialect.type_descriptor(VECTOR(dim=self.dim, storage_format=fmt))  # type: ignore[no-untyped-call]
        if dialect.name in {"postgresql", "cockroachdb"}:
            try:
                from pgvector.sqlalchemy import Vector as PgVector  # pyright: ignore[reportMissingTypeStubs]
            except ImportError:
                return dialect.type_descriptor(JSON())
            return dialect.type_descriptor(PgVector(self.dim))
        if dialect.name == "duckdb":
            return dialect.type_descriptor(_DuckDBVector(self.dim))
        return dialect.type_descriptor(JSON())

    def process_result_value(self, value: Any, dialect: Dialect) -> Optional[list[float]]:
        if value is None:
            return None
        if type(value) is list:
            return type_cast("list[float]", value)
        if isinstance(value, (str, bytes)):
            decoded = decode_json(value)
            return [float(item) for item in decoded]
        if hasattr(value, "tolist"):
            converted = value.tolist()
            return type_cast("list[float]", converted) if type(converted) is list else list(converted)
        return list(value)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(dim={self.dim!r}, storage_format={self.storage_format!r})"

    class Comparator(TypeDecorator.Comparator[list[float]]):
        """Dialect-aware vector distance operators for similarity search.

        Method names and semantics mirror ``pgvector``'s SQLAlchemy comparator so
        existing pgvector-based queries can swap to :class:`Vector` unchanged.
        """

        def _distance(self, other: "Sequence[float]", metric: str) -> "_VectorDistance":
            operand = literal(list(other), type_=self.type)
            return _VectorDistance(self.expr, operand, metric)

        def cosine_distance(self, other: "Sequence[float]") -> "_VectorDistance":
            return self._distance(other, "cosine")

        def l2_distance(self, other: "Sequence[float]") -> "_VectorDistance":
            return self._distance(other, "l2")

        def l1_distance(self, other: "Sequence[float]") -> "_VectorDistance":
            return self._distance(other, "l1")

        def max_inner_product(self, other: "Sequence[float]") -> "_VectorDistance":
            return self._distance(other, "inner_product")

    comparator_factory = Comparator  # pyright: ignore[reportIncompatibleMethodOverride,reportAssignmentType]


class _DuckDBVector(UserDefinedType[list[float]]):
    """DuckDB native ``FLOAT[dim]`` / ``FLOAT[]`` vector column type."""

    cache_ok = True

    def __init__(self, dim: Optional[int] = None) -> None:
        self.dim = dim

    def get_col_spec(self, **kw: Any) -> str:
        return f"FLOAT[{self.dim}]" if self.dim is not None else "FLOAT[]"

    def __repr__(self) -> str:
        return f"_DuckDBVector(dim={self.dim!r})"


class _VectorDistance(ColumnElement[float]):
    """Dialect-deferred vector distance expression.

    The SQL is chosen at compile time so the same expression compiles to native
    operators on each backend:

    - PostgreSQL / CockroachDB → ``<=>`` / ``<->`` / ``<+>`` / ``<#>`` (pgvector)
    - Oracle 23ai → ``VECTOR_DISTANCE(col, :vec, COSINE | EUCLIDEAN | MANHATTAN | DOT)``
    - DuckDB → ``array_cosine_distance`` / ``array_distance`` /
      ``array_negative_inner_product``
    - other dialects → :exc:`NotImplementedError` (no native vector backend)

    ``max_inner_product`` (pgvector ``<#>``, Oracle ``DOT``, DuckDB
    ``array_negative_inner_product``) returns the *negated* inner product on all
    backends, so ascending order yields the nearest match.

    ``_traverse_internals`` makes the expression cache-safe: statements containing
    a vector distance participate in SQLAlchemy's compiled-statement cache keyed on
    the operands and metric.
    """

    _traverse_internals = [
        ("left", InternalTraversal.dp_clauseelement),
        ("right", InternalTraversal.dp_clauseelement),
        ("metric", InternalTraversal.dp_string),
    ]

    def __init__(self, left: "ColumnElement[Any]", right: "ColumnElement[Any]", metric: str) -> None:
        self.left = left
        self.right = right
        self.metric = metric
        self.type = Float()


@compiles(_VectorDistance)
def compile_vector_distance(element: _VectorDistance, compiler: "SQLCompiler", **kw: Any) -> str:
    msg = (
        "Vector distance operations require a native vector backend "
        "(PostgreSQL with pgvector, Oracle 23ai, or DuckDB). The current dialect stores "
        "vectors as JSON and has no distance operator."
    )
    raise NotImplementedError(msg)


@compiles(_VectorDistance, "postgresql")
@compiles(_VectorDistance, "cockroachdb")
def compile_vector_distance_pgvector(element: _VectorDistance, compiler: "SQLCompiler", **kw: Any) -> str:
    operator = _PGVECTOR_OPERATORS[element.metric]
    return f"({compiler.process(element.left, **kw)} {operator} {compiler.process(element.right, **kw)})"


@compiles(_VectorDistance, "oracle")
def compile_vector_distance_oracle(element: _VectorDistance, compiler: "SQLCompiler", **kw: Any) -> str:
    metric = _ORACLE_METRICS[element.metric]
    return f"VECTOR_DISTANCE({compiler.process(element.left, **kw)}, {compiler.process(element.right, **kw)}, {metric})"


@compiles(_VectorDistance, "duckdb")
def compile_vector_distance_duckdb(element: _VectorDistance, compiler: "SQLCompiler", **kw: Any) -> str:
    dim = getattr(element.left.type, "dim", None)
    if dim is None:
        dim = getattr(element.right.type, "dim", None)
    suffix = _DUCKDB_METRICS.get(element.metric)
    if suffix is None:
        msg = (
            f"DuckDB does not provide a native {element.metric!r} vector distance function. "
            "Supported DuckDB metrics are: cosine, l2, inner_product."
        )
        raise NotImplementedError(msg)
    func_name = f"{'list' if dim is None else 'array'}_{suffix}"
    left_sql = compiler.process(element.left, **kw)
    right_sql = compiler.process(cast(element.right, element.right.type), **kw)
    return f"{func_name}({left_sql}, {right_sql})"

"""Declarative query filters with inferred relationship loading."""

import inspect as pyinspect
import threading
from collections.abc import Collection, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, Optional, Union, cast, get_type_hints
from weakref import WeakKeyDictionary

from sqlalchemy import ColumnElement, Select, inspect, or_
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.ext.associationproxy import AssociationProxyInstance
from sqlalchemy.orm import joinedload, selectinload, subqueryload
from typing_extensions import TypeVar

from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.filters import (
    CursorFilter,
    CursorKey,
    FilterGroup,
    LimitOffsetFilter,
    OrderByFilter,
    PaginationFilter,
    RelationshipFilter,
    SearchFilter,
    StatementFilter,
    StatementTypeT,
)
from advanced_alchemy.repository._util import resolve_generic_type_args

if TYPE_CHECKING:
    from sqlalchemy.sql.base import ExecutableOption

    from advanced_alchemy.utils.dependencies import (
        CursorDefaults,
        FilterConfig,
        FilterFieldSpec,
        FilterFieldsSpec,
        SortOrder,
    )

__all__ = ("FilterSet",)

ModelT = TypeVar("ModelT")
_DEFAULT_DIALECT = DefaultDialect()
_HOOK_PARAMETER_COUNT = 2
_CONSTRUCTOR_OPTIONS = {"cursor_defaults", "require_cursor_secret"}
_STANDARD_PARAMETERS = {
    "cursor",
    "page",
    "pageSize",
    "page_size",
    "orderBy",
    "order_by",
    "sortOrder",
    "sort_order",
    "search",
    "searchString",
    "search_string",
}
_RESOLVED_PATH_CACHE: "WeakKeyDictionary[type[Any], dict[str, str]]" = WeakKeyDictionary()
_RESOLVED_PATH_LOCK = threading.Lock()


class _FilterSetPlan:
    """Cached per-class configuration and parameter metadata for a :class:`FilterSet`."""

    __slots__ = (
        "accepted_params",
        "allowed_resolved_sort_fields",
        "cursor_settings",
        "custom_hooks",
        "default_page_size",
        "default_sort_field",
        "max_page_size",
        "model",
        "pagination_type",
        "resolved_sort_map",
        "search_escape_wildcards",
        "search_ignore_case",
        "search_rel_paths",
        "search_targets",
        "sort_nulls",
        "sort_order",
        "specs",
    )

    def __init__(self, cls: "type[FilterSet[Any]]", model: type[Any], config: "FilterConfig") -> None:
        from advanced_alchemy.utils.dependencies import resolve_cursor_settings, resolve_pagination_bounds

        default_page_size, max_page_size = resolve_pagination_bounds(config)
        custom_hooks = _inspect_custom_hooks(cls)
        specs = _build_filter_specs(model, config, custom_hooks)
        search_targets, search_rel_paths = _resolve_search_targets(model, config)
        resolved_sort_map, default_sort_field = _resolve_sort_config(model, config)
        pagination_type = config.get("pagination_type")

        self.model = model
        self.specs = specs
        self.accepted_params = frozenset(s.param_name for s in specs) | _STANDARD_PARAMETERS
        self.custom_hooks = custom_hooks
        self.search_ignore_case: bool = bool(config.get("search_ignore_case", True))
        self.search_escape_wildcards: bool = bool(config.get("search_escape_wildcards", False))
        self.search_targets = search_targets
        self.search_rel_paths = search_rel_paths
        self.pagination_type = pagination_type
        self.default_page_size = default_page_size
        self.max_page_size = max_page_size
        self.resolved_sort_map: Mapping[str, str] = MappingProxyType(resolved_sort_map)
        self.allowed_resolved_sort_fields = frozenset(resolved_sort_map.values())
        self.default_sort_field = default_sort_field
        self.sort_order: SortOrder = config.get("sort_order", "desc")
        self.sort_nulls: Optional[Literal["first", "last"]] = config.get("sort_nulls")
        self.cursor_settings = resolve_cursor_settings(config, model) if pagination_type == "cursor" else None


_PLAN_CACHE: "WeakKeyDictionary[type[Any], _FilterSetPlan]" = WeakKeyDictionary()
_PLAN_CACHE_LOCK = threading.Lock()


def _build_filter_specs(
    model: type[Any],
    config: "FilterConfig",
    custom_hooks: Mapping[str, Any],
) -> "tuple[FilterFieldSpec, ...]":
    """Resolve declared field operators and custom hook parameters into validated specs."""
    from advanced_alchemy.utils.dependencies import FilterFieldSpec, resolve_filter_fields

    fields = config.get("filter_fields", ())
    entries = fields.items() if isinstance(fields, Mapping) else ((f, None) for f in fields)
    specs: list[FilterFieldSpec] = []
    for path, operators in entries:
        normalized = _resolved_path(model, path)
        declaration = {normalized: operators} if operators is not None else (normalized,)
        specs.extend(
            FilterFieldSpec(
                field_path=spec.field_path,
                rel_path=spec.rel_path,
                leaf_field=spec.leaf_field,
                operator=spec.operator,
                param_name=path.replace(".", "__") + "__" + spec.operator,
                value_type=spec.value_type,
            )
            for spec in resolve_filter_fields(cast("Any", declaration), model)
        )
    for name, hint in custom_hooks.items():
        specs.append(
            FilterFieldSpec(
                field_path=name,
                rel_path=(),
                leaf_field=name,
                operator="eq",
                param_name=name,
                value_type=hint,
            )
        )
    names = [s.param_name for s in specs]
    if len(names) != len(set(names)) or set(names) & (_STANDARD_PARAMETERS | _CONSTRUCTOR_OPTIONS):
        msg = "FilterSet query parameter names must be distinct"
        raise ImproperConfigurationError(msg)
    return tuple(specs)


def _resolve_search_targets(
    model: type[Any],
    config: "FilterConfig",
) -> tuple[tuple[tuple[tuple[str, ...], str], ...], tuple[tuple[str, ...], ...]]:
    """Precompute search targets and deduplicated relationship paths."""
    raw_search = config.get("search", ())
    raw_search_paths = (raw_search,) if isinstance(raw_search, str) else raw_search
    search_targets: list[tuple[tuple[str, ...], str]] = []
    search_rel_paths: list[tuple[str, ...]] = []
    for path in raw_search_paths:
        *rels, leaf = _resolved_path(model, path).split(".")
        rel_tuple = tuple(rels)
        search_targets.append((rel_tuple, leaf))
        if rel_tuple and rel_tuple not in search_rel_paths:
            search_rel_paths.append(rel_tuple)
    return tuple(search_targets), tuple(search_rel_paths)


def _resolve_sort_config(model: type[Any], config: "FilterConfig") -> tuple[dict[str, str], Optional[str]]:
    """Validate declared sort fields and resolve dotted/association-proxy paths."""
    from advanced_alchemy.utils.dependencies import normalize_sort_field, normalize_sort_fields

    default_sort = config.get("sort_field")
    default_sort_field = _resolved_path(model, normalize_sort_field(default_sort)) if default_sort else None
    raw_sort_fields = config.get("sort_fields", ())
    if raw_sort_fields:
        normalize_sort_fields([_resolved_path(model, path) for path in raw_sort_fields], model)
        allowed_sort = tuple(raw_sort_fields)
    elif default_sort:
        allowed_sort = (normalize_sort_field(default_sort),)
    else:
        allowed_sort = ()
    return {path: _resolved_path(model, path) for path in allowed_sort}, default_sort_field


def _inspect_custom_hooks(cls: type[Any]) -> Mapping[str, Any]:
    """Validate and collect typed ``filter_*`` hook annotations for a :class:`FilterSet` class."""
    hooks: dict[str, Any] = {}
    for attr in dir(cls):
        if not attr.startswith("filter_") or attr in {"filter_config", "filter_fields"}:
            continue
        method = getattr(cls, attr)
        if not callable(method):
            continue
        parameters = list(pyinspect.signature(method).parameters.values())
        if len(parameters) != _HOOK_PARAMETER_COUNT:
            msg = f"{attr} must accept self and one typed value"
            raise ImproperConfigurationError(msg)
        hints = get_type_hints(method)
        hint = hints.get(parameters[1].name)
        if hint is None:
            msg = f"{attr} must annotate its value parameter"
            raise ImproperConfigurationError(msg)
        hooks[attr[len("filter_") :]] = hint
    return MappingProxyType(hooks)


class FilterSet(StatementFilter, Generic[ModelT]):
    """Reusable typed filters for one mapped model.

    Declare ``filter_fields`` with dotted model paths and instantiate with typed
    double-underscore parameters, such as ``orders__price__ge=10``. Different
    fields match independently; operators on one field share a related row.
    Framework providers validate HTTP values before constructing this object.

    Args:
        cursor_defaults: Application-wide cursor token options, used where the configuration sets none.
        require_cursor_secret: Refuse to issue or accept unsigned cursor tokens.
        **values: Typed field values and configured pagination, ordering or search values.

    Raises:
        ValueError: An unknown query parameter is supplied.
        ImproperConfigurationError: The model, declared fields, or cursor options are invalid.
    """

    model_type: ClassVar[type[Any]]
    filter_fields: "ClassVar[FilterFieldsSpec]" = ()
    sort_fields: ClassVar[Collection[str]] = ()
    search_fields: ClassVar[Collection[str]] = ()
    config: "ClassVar[FilterConfig]" = {}
    auto_load: ClassVar[bool] = True

    def __init__(
        self,
        *,
        cursor_defaults: "Optional[CursorDefaults]" = None,
        require_cursor_secret: bool = False,
        **values: Any,
    ) -> None:
        cls = type(self)
        plan = cls._plan()
        if values and not plan.accepted_params.issuperset(values):
            unknown = values.keys() - plan.accepted_params
            msg = f"Unknown filter parameters: {', '.join(sorted(unknown))}"
            raise ValueError(msg)
        self._values = dict(values)
        self._filters = tuple(self._compile_filters(plan, cursor_defaults, require_cursor_secret))

    @classmethod
    def _plan(cls) -> _FilterSetPlan:
        plan = _PLAN_CACHE.get(cls)
        if plan is not None:
            return plan
        with _PLAN_CACHE_LOCK:
            plan = _PLAN_CACHE.get(cls)
            if plan is None:
                plan = _FilterSetPlan(cls, cls._model(), cls.filter_config())
                _PLAN_CACHE[cls] = plan
            return plan

    @classmethod
    def filter_config(cls) -> "FilterConfig":
        """Return a copy of the declared framework filter configuration."""
        from advanced_alchemy.utils.dependencies import FilterConfig

        config = dict(cls.config)
        for name in FilterConfig.__annotations__:
            if name in {"filter_fields", "sort_fields", "search"}:
                continue
            if hasattr(cls, name):
                config[name] = getattr(cls, name)
        if cls.filter_fields:
            config["filter_fields"] = cls.filter_fields
        if cls.sort_fields:
            config["sort_fields"] = cls.sort_fields
        if cls.search_fields:
            config["search"] = cls.search_fields
        return cast("FilterConfig", config)

    @classmethod
    def parameter_specs(cls) -> "tuple[FilterFieldSpec, ...]":
        """Return query parameter metadata shared by framework adapters."""
        return cls._plan().specs

    def to_statement_filters(self) -> "list[Union[StatementFilter, ColumnElement[bool]]]":
        """Return the compiled primitive filters for explicit query integration.

        Returns:
            A fresh list of native filters and custom SQL expressions.
        """
        return list(self._filters)

    def inferred_load(self, dialect: Any = None) -> "list[ExecutableOption]":
        """Infer loading options for active relationship paths.

        Args:
            dialect: Optional SQLAlchemy dialect, used for composite-key SQL Server loading.

        Returns:
            Joined to-one, select-in collection, or composite SQL Server subquery options.
        """
        is_mssql = getattr(dialect, "name", dialect) == "mssql"
        model = self._plan().model
        options: list[ExecutableOption] = []
        for path in self._active_relationship_paths():
            current: Any = model
            option = None
            for segment in path:
                mapper = inspect(current).mapper
                prop: Any = mapper.relationships[segment]
                if prop.lazy in {"write_only", "dynamic"}:
                    break
                attr = getattr(current, segment)
                composite_mssql = is_mssql and len(mapper.primary_key) > 1
                strategy = (
                    subqueryload if prop.uselist and composite_mssql else selectinload if prop.uselist else joinedload
                )
                option = strategy(attr) if option is None else getattr(option, strategy.__name__)(attr)
                current = prop.mapper.class_
            if option is not None:
                options.append(option)
        return options

    @property
    def load(self) -> "list[ExecutableOption]":
        """Inferred loading options for explicit statement-filter expansion."""
        return self.inferred_load()

    def append_to_statement(
        self, statement: StatementTypeT, model: type[Any], *args: Any, **kwargs: Any
    ) -> StatementTypeT:
        """Apply native filters to a statement.

        Args:
            statement: Statement being filtered.
            model: Expected mapped root model.
            *args: Reserved for the StatementFilter protocol.
            **kwargs: Reserved for the StatementFilter protocol.

        Returns:
            Filtered statement with inferred loaders for entity selects.
        """
        if model is not self._plan().model:
            msg = "FilterSet model does not match the query model"
            raise ValueError(msg)
        for filter_ in self.to_statement_filters():
            statement = (
                filter_.append_to_statement(statement, model)
                if isinstance(filter_, StatementFilter)
                else cast("StatementTypeT", statement.where(filter_))
            )
        if isinstance(statement, Select):
            from advanced_alchemy.repository._util import (
                _filterset_loader_options,  # pyright: ignore[reportPrivateUsage]
            )

            statement = cast(
                "StatementTypeT",
                _filterset_loader_options(
                    statement,
                    [self],
                    kwargs.get("dialect") or _DEFAULT_DIALECT,
                    paginated=any(isinstance(filter_, PaginationFilter) for filter_ in self._filters)
                    or getattr(statement, "_limit_clause", None) is not None
                    or getattr(statement, "_offset_clause", None) is not None,
                ),
            )
        return statement

    @classmethod
    def _model(cls) -> type[Any]:
        model = getattr(cls, "model_type", None)
        if not isinstance(model, type) or inspect(model, raiseerr=False) is None:
            msg = "FilterSet requires a mapped model_type or FilterSet[Model]"
            raise ImproperConfigurationError(msg)
        return model

    @classmethod
    def _custom_hooks(cls) -> Mapping[str, Any]:
        return cls._plan().custom_hooks

    def _compile_filters(
        self,
        plan: _FilterSetPlan,
        cursor_defaults: "Optional[CursorDefaults]",
        require_cursor_secret: bool,
    ) -> "list[Union[StatementFilter, ColumnElement[bool]]]":
        """Build flat native filters, retaining explicit false and zero values.

        Returns:
            Primitive statement filters and custom SQL expressions.

        Raises:
            ValueError: Pagination or ordering values are invalid.
        """
        values = self._values
        pagination_type = plan.pagination_type
        if not values and pagination_type is None and plan.default_sort_field is None:
            return []

        result: list[Union[StatementFilter, ColumnElement[bool]]] = self._compile_value_filters(plan) if values else []
        ordering = self._ordering_filters(plan)
        if pagination_type == "cursor":
            result.append(self._cursor_filter(plan, ordering, cursor_defaults, require_cursor_secret))
        else:
            result.extend(ordering)
        if pagination_type == "limit_offset":
            page = self._value("page", default=1)
            size = self._page_size(plan)
            if not isinstance(page, int) or isinstance(page, bool) or page < 1:
                msg = "Pagination page and page size must be positive integers"
                raise ValueError(msg)
            result.append(LimitOffsetFilter(limit=size, offset=(page - 1) * size))
        return result

    def _compile_value_filters(self, plan: _FilterSetPlan) -> "list[Union[StatementFilter, ColumnElement[bool]]]":
        from advanced_alchemy.utils.dependencies import build_field_filter

        values = self._values
        result: list[Union[StatementFilter, ColumnElement[bool]]] = []
        groups: dict[str, tuple[tuple[str, ...], list[StatementFilter]]] = {}
        hooks = plan.custom_hooks
        for spec in plan.specs:
            value = values.get(spec.param_name)
            if value is None:
                continue
            if spec.param_name in hooks:
                condition = getattr(self, "filter_" + spec.param_name)(value)
                if condition is not None:
                    if not isinstance(condition, (StatementFilter, ColumnElement)):
                        msg = f"Custom filter {spec.param_name!r} must return a filter or SQL expression"
                        raise ValueError(msg)
                    result.append(cast("Union[StatementFilter, ColumnElement[bool]]", condition))
                continue
            built = build_field_filter(
                spec,
                value,
                ignore_case=plan.search_ignore_case,
                escape_wildcards=plan.search_escape_wildcards,
            )
            if built is not None:
                groups.setdefault(spec.field_path, (spec.rel_path, []))[1].append(built)
        for group_path, filters in groups.values():
            if group_path:
                result.append(RelationshipFilter(group_path, filters))
            else:
                result.extend(filters)
        search = self._value("search", "searchString", "search_string")
        if search is not None and plan.search_targets:
            branches: list[StatementFilter] = []
            for rels, leaf in plan.search_targets:
                branch: StatementFilter = SearchFilter(
                    field_name=leaf,
                    value=search,
                    ignore_case=plan.search_ignore_case,
                    escape_wildcards=plan.search_escape_wildcards,
                )
                branches.append(RelationshipFilter(rels, [branch]) if rels else branch)
            result.append(FilterGroup(logical_operator=or_, filters=branches))
        return result

    def _value(self, *names: str, default: Any = None) -> Any:
        values = self._values
        if not values:
            return default
        for name in names:
            value = values.get(name)
            if value is not None:
                return value
        return default

    def _ordering_filters(self, plan: _FilterSetPlan) -> list[StatementFilter]:
        resolved_sort_map = plan.resolved_sort_map
        ordering = self._value("orderBy", "order_by")
        if ordering is None:
            if not resolved_sort_map or plan.default_sort_field is None:
                return []
            sort_order = self._value("sortOrder", "sort_order") or plan.sort_order
            return [OrderByFilter(field_name=plan.default_sort_field, sort_order=sort_order, nulls=plan.sort_nulls)]

        if not resolved_sort_map:
            msg = "No sort fields are configured"
            raise ValueError(msg)

        from advanced_alchemy.utils.dependencies import build_order_by_filters

        raw_tokens: list[str] = ordering.split(",") if isinstance(ordering, str) else list(ordering)
        token_values: list[str] = []
        for raw_token in raw_tokens:
            token = raw_token.strip()
            if not token:
                continue
            sign = token[:1] if token[:1] in {"-", "+"} else ""
            raw = token[1:].strip() if sign else token
            path = raw.replace("__", ".")
            resolved = resolved_sort_map.get(path)
            if resolved is None:
                msg = f"Invalid sort field {path!r}"
                raise ValueError(msg)
            token_values.append(sign + resolved)
        return list(
            build_order_by_filters(
                token_values or None,
                self._value("sortOrder", "sort_order"),
                allowed_fields=plan.allowed_resolved_sort_fields,
                default_field=plan.default_sort_field,
                default_order=plan.sort_order,
                nulls=plan.sort_nulls,
            )
        )

    def _cursor_filter(
        self,
        plan: _FilterSetPlan,
        ordering: list[StatementFilter],
        cursor_defaults: "Optional[CursorDefaults]",
        require_cursor_secret: bool,
    ) -> CursorFilter:
        """Build the cursor filter from the validated ordering, page size, and cursor values."""
        cursor_settings = plan.cursor_settings
        if cursor_settings is None:
            msg = "Cursor pagination is not configured for this FilterSet"
            raise ImproperConfigurationError(msg)
        secret, ttl, encrypted = cursor_settings.token_options(cursor_defaults, require_secret=require_cursor_secret)
        keys: list[CursorKey] = []
        for order in cast("list[OrderByFilter]", ordering):
            if isinstance(order.field_name, str) and "." in order.field_name:
                msg = f"Cursor pagination cannot order by relationship path {order.field_name!r}"
                raise ValueError(msg)
            keys.append(CursorKey(order.field_name, order.sort_order, order.nulls))
        return CursorFilter(
            keys,
            self._page_size(plan),
            self._value("cursor"),
            secret,
            ttl=ttl,
            encrypted=encrypted,
        )

    def _page_size(self, plan: _FilterSetPlan) -> int:
        size = self._value("pageSize", "page_size", default=plan.default_page_size)
        if not isinstance(size, int) or isinstance(size, bool) or size < 1:
            msg = "Pagination page and page size must be positive integers"
            raise ValueError(msg)
        if plan.max_page_size is not None and size > plan.max_page_size:
            msg = f"Pagination page size {size} exceeds maximum allowed size {plan.max_page_size}"
            raise ValueError(msg)
        return size

    def _active_relationship_paths(self) -> tuple[tuple[str, ...], ...]:
        if not self.auto_load:
            return ()
        plan = self._plan()
        paths = {
            spec.rel_path for spec in plan.specs if spec.rel_path and self._values.get(spec.param_name) is not None
        }
        if plan.search_rel_paths and self._value("search", "searchString", "search_string") is not None:
            paths.update(plan.search_rel_paths)
        for filter_ in self._filters:
            if isinstance(filter_, OrderByFilter) and isinstance(filter_.field_name, str) and "." in filter_.field_name:
                paths.add(tuple(filter_.field_name.split(".")[:-1]))
        return tuple(sorted(paths))

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        args = resolve_generic_type_args(cls, FilterSet)
        if (
            "model_type" not in cls.__dict__
            and args
            and isinstance(args[0], type)
            and inspect(args[0], raiseerr=False) is not None
        ):
            cls.model_type = args[0]


def _resolved_path(model: type[Any], path: str) -> str:
    """Expand association proxies into mapped relationship and column paths."""
    model_cache = _RESOLVED_PATH_CACHE.get(model)
    if model_cache is not None and path in model_cache:
        return model_cache[path]

    parts = path.split(".")
    if not parts or any(not p or not p.isidentifier() for p in parts):
        msg = f"Invalid field path {path!r}"
        raise ImproperConfigurationError(msg)
    current: Any = model
    resolved: list[str] = []
    for index, part in enumerate(parts):
        mapper: Any = inspect(current).mapper
        attr = getattr(current, part, None)
        if isinstance(attr, AssociationProxyInstance):
            proxy = cast("Any", attr)
            local: Any = proxy.local_attr
            resolved.append(local.key)
            current = local.property.mapper.class_
            remote: Any = proxy.remote_attr
            resolved.append(remote.key)
            if hasattr(remote.property, "mapper"):
                current = remote.property.mapper.class_
            elif index != len(parts) - 1:
                msg = f"Column in {path!r} cannot contain another field"
                raise ImproperConfigurationError(msg)
        elif part in mapper.relationships:
            resolved.append(part)
            current = mapper.relationships[part].mapper.class_
        elif index == len(parts) - 1 and (part in mapper.column_attrs or hasattr(attr, "expression")):
            resolved.append(part)
        else:
            msg = f"Unknown field {part!r} in {path!r}"
            raise ImproperConfigurationError(msg)
    result = ".".join(resolved)
    with _RESOLVED_PATH_LOCK:
        model_cache = _RESOLVED_PATH_CACHE.get(model)
        if model_cache is None:
            model_cache = {}
            _RESOLVED_PATH_CACHE[model] = model_cache
        model_cache[path] = result
    return result

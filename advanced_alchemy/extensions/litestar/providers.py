# ruff: noqa: B008
"""Application dependency providers generators.

This module contains functions to create dependency providers for services and filters.

You should not have modify this module very often and should only be invoked under normal usage.
"""

import datetime as dt
import inspect
import re
from collections.abc import AsyncGenerator, Callable, Generator, Mapping
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Literal,
    Optional,
    TypeVar,
    Union,
    cast,
    overload,
)
from uuid import UUID

from litestar import Request
from litestar.di import NamedDependency
from litestar.exceptions import ValidationException
from litestar.params import QueryParameter, SkipValidation
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from advanced_alchemy.config import SQLAlchemyAsyncConfig as BaseAsyncConfig
from advanced_alchemy.config import SQLAlchemySyncConfig as BaseSyncConfig
from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.extensions.litestar._di import (
    HAS_LITESTAR_PROVIDER,
    DependencyProvider,
    create_dependency_provider,
    create_type_alias_provider,
    get_provider_callable,
)
from advanced_alchemy.filters import (
    BeforeAfterFilter,
    BooleanFilter,
    ChoicesFilter,
    FilterSet,
    FilterTypes,
    InCollectionFilter,
    LimitOffsetFilter,
    NotInCollectionFilter,
    OrderByFilter,
    SearchFilter,
)
from advanced_alchemy.service import (
    Empty,
    EmptyType,
    ErrorMessages,
    LoadSpec,
    ServiceGroup,
    SQLAlchemyAsyncQueryService,
    SQLAlchemyAsyncRepositoryReadService,
    SQLAlchemyAsyncRepositoryService,
    SQLAlchemySyncQueryService,
    SQLAlchemySyncRepositoryReadService,
    SQLAlchemySyncRepositoryService,
)
from advanced_alchemy.utils.dependencies import (
    ChoiceField,
    CursorDefaults,
    DependencyCache,
    FieldNameType,
    FilterConfig,
    FilterFieldSpec,
    FilterFieldsSpec,
    FilterOperator,
    aggregate_filter_values,
    build_order_by_filters,
    create_cursor_filter_provider,
    create_field_filter_provider,
    create_filterset_dependency,
    create_single_param_filter_provider,
    filter_cache_key,
    filter_field_group_slug,
    filter_parameter_type,
    group_filter_fields,
    normalize_choice_field_types,
    normalize_field_name_types,
    normalize_sort_field,
    normalize_sort_fields,
    resolve_cursor_settings,
    resolve_filter_aliases,
    resolve_filter_fields,
    resolve_pagination_bounds,
)
from advanced_alchemy.utils.singleton import SingletonMeta
from advanced_alchemy.utils.text import camelize

if TYPE_CHECKING:
    from sqlalchemy import Select

    from advanced_alchemy.extensions.litestar.plugins.init.config.asyncio import SQLAlchemyAsyncConfig
    from advanced_alchemy.extensions.litestar.plugins.init.config.sync import SQLAlchemySyncConfig

DTorNone = Optional[dt.datetime]
StringOrNone = Optional[str]
UuidOrNone = Optional[UUID]
IntOrNone = Optional[int]
BooleanOrNone = Optional[bool]
SortOrder = Literal["asc", "desc"]
SortOrderOrNone = Optional[SortOrder]
AsyncServiceT_co = TypeVar("AsyncServiceT_co", bound=SQLAlchemyAsyncRepositoryReadService[Any, Any], covariant=True)
SyncServiceT_co = TypeVar("SyncServiceT_co", bound=SQLAlchemySyncRepositoryReadService[Any, Any], covariant=True)
AsyncQueryServiceT_co = TypeVar("AsyncQueryServiceT_co", bound=SQLAlchemyAsyncQueryService, covariant=True)
SyncQueryServiceT_co = TypeVar("SyncQueryServiceT_co", bound=SQLAlchemySyncQueryService, covariant=True)
ServiceGroupT = TypeVar("ServiceGroupT", bound=ServiceGroup)
_PARAM_PREFIX_NON_WORD_RE = re.compile(r"\W+")

__all__ = (
    "DEPENDENCY_DEFAULTS",
    "ChoiceField",
    "DependencyCache",
    "DependencyDefaults",
    "FieldNameType",
    "FilterConfig",
    "FilterFieldsSpec",
    "FilterOperator",
    "ServiceGroup",
    "SingletonMeta",
    "create_filter_dependencies",
    "create_service_dependencies",
    "create_service_provider",
    "dep_cache",
)

_CACHE_NAMESPACE = "advanced_alchemy.extensions.litestar.providers"

_ASYNC_SERVICE_BASES: tuple[type[Any], ...] = (
    SQLAlchemyAsyncQueryService,
    SQLAlchemyAsyncRepositoryReadService,
)
"""Service base classes that require an async dependency provider."""


class DependencyDefaults:
    FILTERS_DEPENDENCY_KEY: str = "filters"
    """Key for the filters dependency."""
    CREATED_FILTER_DEPENDENCY_KEY: str = "created_filter"
    """Key for the created filter dependency."""
    ID_FILTER_DEPENDENCY_KEY: str = "id_filter"
    """Key for the id filter dependency."""
    LIMIT_OFFSET_FILTER_DEPENDENCY_KEY: str = "limit_offset_filter"
    """Key for the limit offset dependency."""
    UPDATED_FILTER_DEPENDENCY_KEY: str = "updated_filter"
    """Key for the updated filter dependency."""
    ORDER_BY_FILTER_DEPENDENCY_KEY: str = "order_by_filter"
    """Key for the order by dependency."""
    SEARCH_FILTER_DEPENDENCY_KEY: str = "search_filter"
    """Key for the search filter dependency."""
    CURSOR_FILTER_DEPENDENCY_KEY: str = "cursor_filter"
    """Key for the cursor pagination dependency."""
    DEFAULT_PAGINATION_SIZE: int = 20
    """Default pagination size."""
    prefix: Optional[str] = None
    """Optional namespace prefix for dependency keys."""

    def __init__(
        self,
        filters_key: Optional[str] = None,
        created_filter_key: Optional[str] = None,
        id_filter_key: Optional[str] = None,
        limit_offset_filter_key: Optional[str] = None,
        updated_filter_key: Optional[str] = None,
        order_by_filter_key: Optional[str] = None,
        search_filter_key: Optional[str] = None,
        default_pagination_size: Optional[int] = None,
        prefix: Optional[str] = None,
        cursor_filter_key: Optional[str] = None,
    ) -> None:
        if prefix is not None:
            self.prefix = prefix
        clean_prefix = self.prefix.rstrip("_") if self.prefix else ""
        prefix_clean = f"{clean_prefix}_" if clean_prefix else ""
        has_prefix = bool(prefix_clean)
        cls = type(self)

        for attr, explicit_key in (
            ("FILTERS_DEPENDENCY_KEY", filters_key),
            ("CREATED_FILTER_DEPENDENCY_KEY", created_filter_key),
            ("ID_FILTER_DEPENDENCY_KEY", id_filter_key),
            ("LIMIT_OFFSET_FILTER_DEPENDENCY_KEY", limit_offset_filter_key),
            ("UPDATED_FILTER_DEPENDENCY_KEY", updated_filter_key),
            ("ORDER_BY_FILTER_DEPENDENCY_KEY", order_by_filter_key),
            ("SEARCH_FILTER_DEPENDENCY_KEY", search_filter_key),
            ("CURSOR_FILTER_DEPENDENCY_KEY", cursor_filter_key),
        ):
            if explicit_key is not None or has_prefix:
                base = explicit_key if explicit_key is not None else cast("str", getattr(cls, attr))
                object.__setattr__(self, attr, f"{prefix_clean}{base}" if has_prefix else base)

        if default_pagination_size is not None:
            object.__setattr__(self, "DEFAULT_PAGINATION_SIZE", default_pagination_size)


DEPENDENCY_DEFAULTS = DependencyDefaults()


dep_cache = DependencyCache()


def _attach_service_provider_signature(
    provider: Callable[..., Any],
    session_dependency_key: str,
    param_annotation: Any,
    return_annotation: Any,
) -> Callable[..., Any]:
    session_param = inspect.Parameter(
        name=session_dependency_key,
        kind=inspect.Parameter.POSITIONAL_OR_KEYWORD,
        annotation=param_annotation,
    )
    provider.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        parameters=[session_param],
        return_annotation=return_annotation,
    )
    provider.__annotations__ = {
        session_dependency_key: param_annotation,
        "return": return_annotation,
    }
    return provider


def _is_async_provider_target(
    service_class: type[Any],
    config: "Optional[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]",
) -> bool:
    if issubclass(service_class, ServiceGroup):
        group_async = service_class.is_async_group()
        if group_async is not None:
            return group_async
        if isinstance(config, BaseSyncConfig):
            return False
        if isinstance(config, BaseAsyncConfig):
            return True
        return True
    return issubclass(service_class, _ASYNC_SERVICE_BASES)


def _with_dep_defaults_prefix(
    dep_defaults: Optional[DependencyDefaults],
    prefix: str,
) -> DependencyDefaults:
    if dep_defaults is None:
        return DependencyDefaults(prefix=prefix)
    cls = type(dep_defaults)
    old_prefix = f"{dep_defaults.prefix.rstrip('_')}_" if dep_defaults.prefix else ""
    cursor_key = dep_defaults.CURSOR_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix)
    extra: dict[str, Any] = (
        {} if cursor_key == DependencyDefaults.CURSOR_FILTER_DEPENDENCY_KEY else {"cursor_filter_key": cursor_key}
    )
    return cls(
        filters_key=dep_defaults.FILTERS_DEPENDENCY_KEY.removeprefix(old_prefix),
        created_filter_key=dep_defaults.CREATED_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix),
        id_filter_key=dep_defaults.ID_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix),
        limit_offset_filter_key=dep_defaults.LIMIT_OFFSET_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix),
        updated_filter_key=dep_defaults.UPDATED_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix),
        order_by_filter_key=dep_defaults.ORDER_BY_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix),
        search_filter_key=dep_defaults.SEARCH_FILTER_DEPENDENCY_KEY.removeprefix(old_prefix),
        default_pagination_size=dep_defaults.DEFAULT_PAGINATION_SIZE,
        prefix=prefix,
        **extra,
    )


@overload
def create_service_provider(
    service_class: type["AsyncServiceT_co"],
    /,
    statement: "Optional[Select[Any]]" = None,
    config: "Optional[SQLAlchemyAsyncConfig]" = None,
    error_messages: "Optional[Union[ErrorMessages, EmptyType]]" = Empty,
    load: "Optional[LoadSpec]" = None,
    execution_options: "Optional[dict[str, Any]]" = None,
    uniquify: Optional[bool] = None,
    count_with_window_function: Optional[bool] = None,
) -> Callable[..., AsyncGenerator[AsyncServiceT_co, None]]: ...


@overload
def create_service_provider(
    service_class: type["SyncServiceT_co"],
    /,
    statement: "Optional[Select[Any]]" = None,
    config: "Optional[SQLAlchemySyncConfig]" = None,
    error_messages: "Optional[Union[ErrorMessages, EmptyType]]" = Empty,
    load: "Optional[LoadSpec]" = None,
    execution_options: "Optional[dict[str, Any]]" = None,
    uniquify: Optional[bool] = None,
    count_with_window_function: Optional[bool] = None,
) -> Callable[..., Generator[SyncServiceT_co, None, None]]: ...


@overload
def create_service_provider(
    service_class: type["AsyncQueryServiceT_co"],
    /,
    *,
    config: "Optional[SQLAlchemyAsyncConfig]" = None,
) -> Callable[..., AsyncGenerator[AsyncQueryServiceT_co, None]]: ...


@overload
def create_service_provider(
    service_class: type["SyncQueryServiceT_co"],
    /,
    *,
    config: "Optional[SQLAlchemySyncConfig]" = None,
) -> Callable[..., Generator[SyncQueryServiceT_co, None, None]]: ...


@overload
def create_service_provider(
    service_class: type["ServiceGroupT"],
    /,
    statement: "Optional[Select[Any]]" = None,
    config: "Optional[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]" = None,
    error_messages: "Optional[Union[ErrorMessages, EmptyType]]" = Empty,
    load: "Optional[LoadSpec]" = None,
    execution_options: "Optional[dict[str, Any]]" = None,
    uniquify: Optional[bool] = None,
    count_with_window_function: Optional[bool] = None,
) -> Callable[..., Union[AsyncGenerator[ServiceGroupT, None], Generator[ServiceGroupT, None, None]]]: ...


def create_service_provider(
    service_class: type[
        Union[
            "AsyncServiceT_co",
            "SyncServiceT_co",
            "AsyncQueryServiceT_co",
            "SyncQueryServiceT_co",
            "ServiceGroupT",
        ]
    ],
    /,
    statement: "Optional[Select[Any]]" = None,
    config: "Optional[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]" = None,
    error_messages: "Optional[Union[ErrorMessages, EmptyType]]" = Empty,
    load: "Optional[LoadSpec]" = None,
    execution_options: "Optional[dict[str, Any]]" = None,
    uniquify: Optional[bool] = None,
    count_with_window_function: Optional[bool] = None,
) -> Callable[
    ...,
    Union[
        "AsyncGenerator[Union[AsyncServiceT_co, AsyncQueryServiceT_co, ServiceGroupT], None]",
        "Generator[Union[SyncServiceT_co, SyncQueryServiceT_co, ServiceGroupT], None, None]",
    ],
]:
    """Create a dependency provider for a service or ServiceGroup with a configurable session key.

    Args:
        service_class: The service or ServiceGroup class to instantiate per request.
        statement: An optional SQLAlchemy Select statement to scope a single service.
        config: An optional SQLAlchemy configuration object.
        error_messages: Optional custom error messages for the service.
        load: Optional LoadSpec for eager loading relationships on a single service.
        execution_options: Optional dictionary of execution options for SQLAlchemy.
        uniquify: Optional flag to uniquify results.
        count_with_window_function: Optional flag to use window function for counting.

    Returns:
        A dependency provider function suitable for Litestar's DI system.
    """
    is_group = issubclass(service_class, ServiceGroup)
    if is_group and (statement is not None or load is not None):
        msg = "Group-wide 'statement' and 'load' options are not supported for ServiceGroup; configure them on individual service classes."
        raise ImproperConfigurationError(msg)
    if issubclass(service_class, (SQLAlchemyAsyncQueryService, SQLAlchemySyncQueryService)):
        repository_options = {
            "statement": statement,
            "error_messages": None if error_messages is Empty else error_messages,
            "load": load,
            "execution_options": execution_options,
            "uniquify": uniquify,
            "count_with_window_function": count_with_window_function,
        }
        unsupported = [f"'{name}'" for name, value in repository_options.items() if value is not None]
        if unsupported:
            msg = f"Repository options {', '.join(unsupported)} are not supported for query services."
            raise ImproperConfigurationError(msg)

    session_dependency_key = config.session_dependency_key if config else "db_session"
    is_async = _is_async_provider_target(service_class, config)

    def _enter_target(db_session: Any) -> Any:
        if is_group:
            group_cls = cast("type[ServiceGroup]", service_class)
            return group_cls.new(
                session=db_session,
                config=config,
                error_messages=error_messages,
                execution_options=execution_options,
                uniquify=uniquify,
                count_with_window_function=count_with_window_function,
            )
        if issubclass(service_class, SQLAlchemyAsyncQueryService):
            async_query_cls = cast("type[SQLAlchemyAsyncQueryService]", service_class)
            return async_query_cls.new(
                session=db_session,
                config=cast("Optional[SQLAlchemyAsyncConfig]", config),
            )
        if issubclass(service_class, SQLAlchemySyncQueryService):
            sync_query_cls = cast("type[SQLAlchemySyncQueryService]", service_class)
            return sync_query_cls.new(
                session=db_session,
                config=cast("Optional[SQLAlchemySyncConfig]", config),
            )
        if is_async:
            async_svc_cls = cast("type[SQLAlchemyAsyncRepositoryService[Any, Any]]", service_class)
            return async_svc_cls.new(
                session=db_session,
                statement=statement,
                config=cast("Optional[SQLAlchemyAsyncConfig]", config),
                error_messages=error_messages,
                load=load,
                execution_options=execution_options,
                uniquify=uniquify,
                count_with_window_function=count_with_window_function,
            )
        sync_svc_cls = cast("type[SQLAlchemySyncRepositoryService[Any, Any]]", service_class)
        return sync_svc_cls.new(
            session=db_session,
            statement=statement,
            config=cast("Optional[SQLAlchemySyncConfig]", config),
            error_messages=error_messages,
            load=load,
            execution_options=execution_options,
            uniquify=uniquify,
            count_with_window_function=count_with_window_function,
        )

    if is_async:
        async_session_type_annotation = NamedDependency[SkipValidation[Optional[AsyncSession]]]
        return_type_annotation = AsyncGenerator[service_class, None]  # type: ignore[valid-type]

        async def provide_service_async(*args: Any, **kwargs: Any) -> "AsyncGenerator[Any, None]":
            db_session = cast("Optional[AsyncSession]", args[0] if args else kwargs.get(session_dependency_key))
            async with _enter_target(db_session) as service:
                yield service

        return _attach_service_provider_signature(
            provide_service_async,
            session_dependency_key,
            async_session_type_annotation,
            return_type_annotation,
        )

    sync_session_type_annotation = NamedDependency[SkipValidation[Optional[Session]]]
    return_type_annotation = Generator[service_class, None, None]  # type: ignore[misc,assignment,valid-type]

    def provide_service_sync(*args: Any, **kwargs: Any) -> "Generator[Any, None, None]":
        db_session = cast("Optional[Session]", args[0] if args else kwargs.get(session_dependency_key))
        with _enter_target(db_session) as service:
            yield service

    return _attach_service_provider_signature(
        provide_service_sync,
        session_dependency_key,
        sync_session_type_annotation,
        return_type_annotation,
    )


def _resolve_single_service_dep_defaults(
    key: str,
    dep_defaults: "Optional[DependencyDefaults]",
    scoped_filters: bool,
) -> "DependencyDefaults":
    """Resolve effective filter dependency defaults for a single service provider."""
    if dep_defaults is None:
        return DependencyDefaults(prefix=key) if scoped_filters else DEPENDENCY_DEFAULTS
    if scoped_filters and not getattr(dep_defaults, "prefix", None):
        return _with_dep_defaults_prefix(dep_defaults, key)
    return dep_defaults


def _create_service_group_filter_dependencies(
    service_class: "type[ServiceGroup]",
    key: str,
    filters: "Union[FilterConfig, type[FilterSet[Any]], Mapping[str, Union[FilterConfig, type[FilterSet[Any]]]]]",
    dep_defaults: "Optional[DependencyDefaults]",
    scoped_filters: bool,
) -> dict[str, DependencyProvider]:
    """Create scoped filter dependencies for each configured service in a ServiceGroup."""
    if not isinstance(cast("Any", filters), Mapping):
        msg = f"ServiceGroup filters must map service attribute names to FilterConfig dictionaries on {service_class.__name__}."
        raise ImproperConfigurationError(msg)
    group_fields = service_class.service_fields()
    base_prefix = ""
    if dep_defaults is not None and getattr(dep_defaults, "prefix", None):
        base_prefix = cast("str", dep_defaults.prefix).rstrip("_")
    elif scoped_filters:
        base_prefix = key.rstrip("_")
    deps: dict[str, DependencyProvider] = {}
    for attr_name, attr_filter_config in cast(
        "Mapping[str, Union[FilterConfig, type[FilterSet[Any]]]]", filters
    ).items():
        if attr_name not in group_fields:
            msg = f"Filter configuration key {attr_name!r} does not match any service attribute on {service_class.__name__}."
            raise ImproperConfigurationError(msg)
        if not attr_filter_config:
            continue
        scoped_prefix = f"{base_prefix}_{attr_name}" if base_prefix else attr_name
        attr_defaults = _with_dep_defaults_prefix(dep_defaults, scoped_prefix)
        if isinstance(attr_filter_config, type):
            deps.update(create_filter_dependencies(attr_filter_config, attr_defaults))
            continue
        if attr_filter_config.get("filter_fields") is not None or attr_filter_config.get("sort_fields") is not None:
            member_class = group_fields[attr_name]
            model = getattr(getattr(member_class, "repository_type", None), "model_type", None)
            deps.update(create_filter_dependencies(attr_filter_config, attr_defaults, model=model))
        else:
            deps.update(create_filter_dependencies(attr_filter_config, attr_defaults))
    return deps


def create_service_dependencies(
    service_class: type[
        Union[
            "AsyncServiceT_co",
            "SyncServiceT_co",
            "AsyncQueryServiceT_co",
            "SyncQueryServiceT_co",
            "ServiceGroupT",
        ]
    ],
    /,
    key: Optional[str] = None,
    statement: "Optional[Select[Any]]" = None,
    config: "Optional[Union[SQLAlchemyAsyncConfig, SQLAlchemySyncConfig]]" = None,
    error_messages: "Optional[Union[ErrorMessages, EmptyType]]" = Empty,
    load: "Optional[LoadSpec]" = None,
    execution_options: "Optional[dict[str, Any]]" = None,
    filters: "Optional[Union[FilterConfig, type[FilterSet[Any]], Mapping[str, Union[FilterConfig, type[FilterSet[Any]]]]]]" = None,
    uniquify: Optional[bool] = None,
    count_with_window_function: Optional[bool] = None,
    dep_defaults: "Optional[DependencyDefaults]" = None,
    scoped_filters: bool = False,
) -> dict[Any, DependencyProvider]:
    """Create dependency providers for a service or ServiceGroup and optional filters.

    On Litestar 3.0, registers a type-keyed alias provider for ``service_class``
    forwarding from ``key`` when ``key`` is supplied, or registers the service
    provider directly under ``service_class`` when ``key`` is ``None``.

    Args:
        service_class: The service or ServiceGroup class to create a dependency provider for.
        key: The named key to use for the dependency provider. Required on Litestar 2.x;
            optional on Litestar 3.0.
        statement: The statement to use for a single service.
        config: The configuration to use for the service.
        error_messages: The error messages to use for the service.
        load: The load spec to use for a single service.
        execution_options: The execution options to use for the service.
        filters: Filter configuration for a single service, or mapping of service attribute name to FilterConfig for a ServiceGroup.
        uniquify: Whether to uniquify the service.
        count_with_window_function: Whether to count with a window function.
        dep_defaults: The dependency defaults to use for the service.
        scoped_filters: Whether to scope the filter dependency keys to the service key.

    Raises:
        ImproperConfigurationError: If ``key`` is ``None`` on Litestar 2.x.

    Returns:
        A dictionary of dependency providers for the service or ServiceGroup.
    """
    if key is None and not HAS_LITESTAR_PROVIDER:
        msg = "A string 'key' is required for create_service_dependencies when using Litestar 2.x."
        raise ImproperConfigurationError(msg)

    is_group = issubclass(service_class, ServiceGroup)
    provider_factory: Callable[..., Callable[..., Any]] = cast("Any", create_service_provider)
    svc = provider_factory(
        service_class,
        statement,
        config,
        error_messages,
        load,
        execution_options,
        uniquify,
        count_with_window_function,
    )
    deps: dict[Any, DependencyProvider]
    if key is None:
        deps = {service_class: create_dependency_provider(svc, key=service_class, sync_to_thread=False)}
    else:
        deps = {key: create_dependency_provider(svc, key=key, sync_to_thread=False)}
        if HAS_LITESTAR_PROVIDER:
            deps[service_class] = create_type_alias_provider(key, service_class)
    if not filters:
        return deps

    prefix_key = key if key is not None else service_class.__name__
    if is_group:
        deps.update(
            _create_service_group_filter_dependencies(
                cast("type[ServiceGroup]", service_class),
                prefix_key,
                filters,
                dep_defaults,
                scoped_filters,
            )
        )
        return deps

    effective_dep_defaults = _resolve_single_service_dep_defaults(prefix_key, dep_defaults, scoped_filters)
    if isinstance(filters, type):
        deps.update(create_filter_dependencies(filters, effective_dep_defaults))
        return deps
    filter_config = cast("FilterConfig", filters)
    if filter_config.get("filter_fields") is not None or filter_config.get("sort_fields") is not None:
        model = getattr(getattr(service_class, "repository_type", None), "model_type", None)
        deps.update(create_filter_dependencies(filter_config, effective_dep_defaults, model=model))
    else:
        deps.update(create_filter_dependencies(filter_config, effective_dep_defaults))
    return deps


def _litestar_query_param(alias: str, **kwargs: Any) -> Any:
    return QueryParameter(name=alias, **kwargs)


def create_filter_dependencies(
    config: Union[FilterConfig, type[FilterSet[Any]]],
    dep_defaults: DependencyDefaults = DEPENDENCY_DEFAULTS,
    model: Optional[type[Any]] = None,
) -> dict[str, DependencyProvider]:
    """Create a dependency provider for the combined filter function.

    Args:
        config: FilterConfig instance with desired settings.
        dep_defaults: Dependency defaults to use for the filter dependencies
        model: Optional SQLAlchemy model class for inferring ``filter_fields`` and validating ``sort_fields``.

    Returns:
        A dependency provider function for the combined filter function.
    """
    prefix = getattr(dep_defaults, "prefix", None)
    if isinstance(config, type):
        provide = create_dependency_provider(
            create_filterset_dependency(
                config,
                prefix=prefix,
                query_param_factory=_litestar_query_param,
                request_annotation=Request[Any, Any, Any],
                cursor_defaults_getter=_cursor_defaults,
                error_factory=lambda exc: ValidationException(detail=str(exc)),
            ),
            key=dep_defaults.FILTERS_DEPENDENCY_KEY,
            sync_to_thread=False,
        )
        clean_prefix = prefix.strip() if prefix else ""
        if clean_prefix:
            provide = _scope_filter_provider(
                provide,
                _normalize_param_prefix(clean_prefix),
                key=dep_defaults.FILTERS_DEPENDENCY_KEY,
            )
        return {dep_defaults.FILTERS_DEPENDENCY_KEY: provide}
    aliases = resolve_filter_aliases(config, prefix=prefix, model=model)
    cache_key = filter_cache_key(_CACHE_NAMESPACE, config, dep_defaults, aliases, model=model)
    deps = cast("Optional[dict[str, DependencyProvider]]", dep_cache.get_dependencies(cache_key))
    if deps is not None:
        return deps
    deps = _create_statement_filters(config, dep_defaults, aliases=aliases, model=model)
    dep_cache.add_dependencies(cache_key, deps)
    return deps


def _create_repeatable_order_by_filter_provider(
    allowed_fields: frozenset[str],
    default_field: Optional[str],
    sort_order_default: SortOrder = "desc",
    alias_for: Callable[[str], str] = camelize,
    nulls_default: Optional[Literal["first", "last"]] = None,
) -> Callable[..., list[OrderByFilter]]:
    allowed_display = ", ".join(sorted(allowed_fields))

    def provide_order_by(
        field_name: Annotated[
            Optional[list[str]],
            QueryParameter(
                title="Order by fields",
                description=f"Repeatable sort fields (prefix '-' for descending). Allowed: {allowed_display}",
                name=alias_for("order_by"),
            ),
        ] = None,
        sort_order: Annotated[
            SortOrderOrNone,
            QueryParameter(
                title="Sort order",
                name=alias_for("sort_order"),
            ),
        ] = None,
    ) -> list[OrderByFilter]:
        try:
            return build_order_by_filters(
                field_name,
                sort_order,
                allowed_fields=allowed_fields,
                default_field=default_field,
                default_order=sort_order_default,
                nulls=nulls_default,
            )
        except ValueError as exc:
            raise ValidationException(detail=str(exc)) from exc

    return provide_order_by


def _create_order_by_filter_provider(
    sort_field: Union[str, set[str], list[str]],
    sort_order_default: SortOrder = "desc",
    alias_for: Callable[[str], str] = camelize,
    nulls_default: Optional[Literal["first", "last"]] = None,
) -> Callable[..., OrderByFilter]:
    sort_field_default = normalize_sort_field(sort_field)

    def provide_order_by(
        field_name: Annotated[
            StringOrNone,
            QueryParameter(
                title="Order by field",
                name=alias_for("order_by"),
            ),
        ] = sort_field_default,
        sort_order: Annotated[
            SortOrderOrNone,
            QueryParameter(
                title="Field to search",
                name=alias_for("sort_order"),
            ),
        ] = sort_order_default,
    ) -> OrderByFilter:
        return OrderByFilter(field_name=field_name, sort_order=sort_order or sort_order_default, nulls=nulls_default)  # type: ignore[arg-type]

    return provide_order_by


def _cursor_defaults(request: Request[Any, Any, Any]) -> Optional[CursorDefaults]:
    """Return the cursor token options of the application's SQLAlchemy plugin, if one is registered."""
    from advanced_alchemy.extensions.litestar.plugins.init.plugin import SQLAlchemyInitPlugin

    try:
        return request.app.plugins.get(SQLAlchemyInitPlugin).cursor_defaults
    except KeyError:
        return None


def _create_statement_filters(  # noqa: C901, PLR0915
    config: FilterConfig,
    dep_defaults: DependencyDefaults = DEPENDENCY_DEFAULTS,
    *,
    include_aggregate: bool = True,
    aliases: Optional[dict[str, str]] = None,
    model: Optional[type[Any]] = None,
) -> dict[str, DependencyProvider]:
    """Create filter dependencies based on configuration.

    Args:
        config (FilterConfig): Configuration dictionary specifying which filters to enable
        dep_defaults (DependencyDefaults): Dependency defaults to use for the filter dependencies
        include_aggregate: Include the combined dependency in the result.
        aliases: Previously resolved public query names.
        model: Optional SQLAlchemy model class for inferring ``filter_fields`` and validating ``sort_fields``.

    Returns:
        dict[str, DependencyProvider]: Dictionary of filter provider functions
    """
    filters: dict[str, DependencyProvider] = {}
    prefix = getattr(dep_defaults, "prefix", None)
    clean_prefix = prefix.rstrip("_") if isinstance(prefix, str) else ""
    prefix_str = f"{clean_prefix}_" if clean_prefix else ""
    alias_for = (
        resolve_filter_aliases(config, prefix=clean_prefix or None, model=model) if aliases is None else aliases
    ).__getitem__

    if config.get("id_filter", False):

        def provide_id_filter(  # pyright: ignore[reportUnknownParameterType]
            ids: Annotated[Optional[list[str]], QueryParameter(name=alias_for("ids"))] = None,
        ) -> InCollectionFilter:  # pyright: ignore[reportMissingTypeArgument]
            return InCollectionFilter(field_name=config.get("id_field", "id"), values=ids)

        id_key = dep_defaults.ID_FILTER_DEPENDENCY_KEY
        filters[id_key] = create_dependency_provider(provide_id_filter, key=id_key, sync_to_thread=False)  # pyright: ignore[reportUnknownArgumentType]

    if config.get("created_at", False):

        def provide_created_filter(
            created_at_before: Annotated[DTorNone, QueryParameter(name=alias_for("created_before"))] = None,
            created_at_after: Annotated[DTorNone, QueryParameter(name=alias_for("created_after"))] = None,
        ) -> BeforeAfterFilter:
            return BeforeAfterFilter("created_at", created_at_before, created_at_after)

        created_key = dep_defaults.CREATED_FILTER_DEPENDENCY_KEY
        filters[created_key] = create_dependency_provider(provide_created_filter, key=created_key, sync_to_thread=False)

    if config.get("updated_at", False):

        def provide_updated_filter(
            updated_at_before: Annotated[DTorNone, QueryParameter(name=alias_for("updated_before"))] = None,
            updated_at_after: Annotated[DTorNone, QueryParameter(name=alias_for("updated_after"))] = None,
        ) -> BeforeAfterFilter:
            return BeforeAfterFilter("updated_at", updated_at_before, updated_at_after)

        updated_key = dep_defaults.UPDATED_FILTER_DEPENDENCY_KEY
        filters[updated_key] = create_dependency_provider(provide_updated_filter, key=updated_key, sync_to_thread=False)

    default_pagination_size, max_pagination_size = resolve_pagination_bounds(
        config, default_size=dep_defaults.DEFAULT_PAGINATION_SIZE
    )
    if config.get("pagination_type") == "limit_offset":

        def provide_limit_offset_pagination(
            current_page: Annotated[int, QueryParameter(ge=1, name=alias_for("current_page"))] = 1,
            page_size: Annotated[
                int,
                QueryParameter(
                    name=alias_for("page_size"),
                    ge=1,
                    le=max_pagination_size,
                ),
            ] = default_pagination_size,
        ) -> LimitOffsetFilter:
            return LimitOffsetFilter(page_size, page_size * (current_page - 1))

        limit_offset_key = dep_defaults.LIMIT_OFFSET_FILTER_DEPENDENCY_KEY
        filters[limit_offset_key] = create_dependency_provider(
            provide_limit_offset_pagination,
            key=limit_offset_key,
            sync_to_thread=False,
        )
    elif config.get("pagination_type") == "cursor":
        cursor_key = dep_defaults.CURSOR_FILTER_DEPENDENCY_KEY
        filters[cursor_key] = create_dependency_provider(
            create_cursor_filter_provider(
                resolve_cursor_settings(config, model),
                alias_for,
                default_pagination_size,
                max_pagination_size,
                repeatable_order=bool(config.get("sort_fields")),
                query_param_factory=_litestar_query_param,
                request_annotation=Request[Any, Any, Any],
                cursor_defaults_getter=_cursor_defaults,
                error_factory=lambda exc, _field_alias: ValidationException(detail=str(exc)),
                sort_order_param_kwargs={"title": "Sort order"},
            ),
            key=cursor_key,
            sync_to_thread=False,
        )

    if search_fields := config.get("search"):
        parsed_field_names = set(search_fields.split(",")) if isinstance(search_fields, str) else set(search_fields)

        def provide_search_filter(
            search_string: Annotated[
                StringOrNone,
                QueryParameter(
                    name=alias_for("search_string"),
                    title="Field to search",
                ),
            ] = None,
            ignore_case: Annotated[
                BooleanOrNone,
                QueryParameter(
                    name=alias_for("search_ignore_case"),
                    title="Search should be case sensitive",
                ),
            ] = config.get("search_ignore_case", False),
        ) -> SearchFilter:
            return SearchFilter(
                field_name=parsed_field_names,
                value=search_string,  # type: ignore[arg-type]
                ignore_case=ignore_case or False,
                escape_wildcards=config.get("search_escape_wildcards", False),
            )

        search_key = dep_defaults.SEARCH_FILTER_DEPENDENCY_KEY
        filters[search_key] = create_dependency_provider(provide_search_filter, key=search_key, sync_to_thread=False)

    order_by_provided = config.get("pagination_type") != "cursor"
    if order_by_provided and (sort_fields_cfg := config.get("sort_fields")):
        allowed_sort_fields = frozenset(normalize_sort_fields(sort_fields_cfg, model=model))
        raw_default_sort = config.get("sort_field")
        default_sort_field = normalize_sort_field(raw_default_sort) if raw_default_sort else None
        if default_sort_field is not None and default_sort_field not in allowed_sort_fields:
            msg = f"Default sort_field {default_sort_field!r} must be included in sort_fields"
            raise ImproperConfigurationError(msg)
        order_by_key = dep_defaults.ORDER_BY_FILTER_DEPENDENCY_KEY
        filters[order_by_key] = create_dependency_provider(
            _create_repeatable_order_by_filter_provider(
                allowed_sort_fields,
                default_sort_field,
                config.get("sort_order", "desc"),
                alias_for,
                config.get("sort_nulls"),
            ),
            key=order_by_key,
            sync_to_thread=False,
        )
    elif order_by_provided and (sort_field := config.get("sort_field")):
        order_by_key = dep_defaults.ORDER_BY_FILTER_DEPENDENCY_KEY
        filters[order_by_key] = create_dependency_provider(
            _create_order_by_filter_provider(
                sort_field, config.get("sort_order", "desc"), alias_for, config.get("sort_nulls")
            ),
            key=order_by_key,
            sync_to_thread=False,
        )

    if not_in_fields := config.get("not_in_fields"):
        for field_def in normalize_field_name_types(not_in_fields):
            param_name = f"{field_def.name}_not_in"
            not_in_provider = create_single_param_filter_provider(
                param_name=param_name,
                query_annotation=cast("Any", Annotated)[
                    cast("Any", Optional)[cast("Any", list)[field_def.type_hint]],
                    QueryParameter(name=alias_for(param_name)),
                ],
                return_annotation=cast("Any", Optional)[cast("Any", NotInCollectionFilter)[field_def.type_hint]],
                builder=_make_collection_filter_builder(NotInCollectionFilter, field_def.name),
                provider_name=f"provide_not_in_filter_{field_def.name}",
            )
            not_in_key = f"{prefix_str}{field_def.name}_not_in_filter"
            filters[not_in_key] = create_dependency_provider(not_in_provider, key=not_in_key, sync_to_thread=False)

    if in_fields := config.get("in_fields"):
        for field_def in normalize_field_name_types(in_fields):
            param_name = f"{field_def.name}_in"
            in_provider = create_single_param_filter_provider(
                param_name=param_name,
                query_annotation=cast("Any", Annotated)[
                    cast("Any", Optional)[cast("Any", list)[field_def.type_hint]],
                    QueryParameter(name=alias_for(param_name)),
                ],
                return_annotation=cast("Any", Optional)[cast("Any", InCollectionFilter)[field_def.type_hint]],
                builder=_make_collection_filter_builder(InCollectionFilter, field_def.name),
                provider_name=f"provide_in_filter_{field_def.name}",
            )
            in_key = f"{prefix_str}{field_def.name}_in_filter"
            filters[in_key] = create_dependency_provider(in_provider, key=in_key, sync_to_thread=False)

    if boolean_fields := config.get("boolean_fields"):
        for boolean_field_def in normalize_field_name_types(boolean_fields):
            boolean_provider = create_single_param_filter_provider(
                param_name=f"{boolean_field_def.name}_boolean",
                query_annotation=Annotated[BooleanOrNone, QueryParameter(name=alias_for(boolean_field_def.name))],
                return_annotation=Optional[BooleanFilter],
                builder=_make_boolean_filter_builder(boolean_field_def.name),
                provider_name=f"provide_boolean_filter_{boolean_field_def.name}",
            )
            boolean_key = f"{prefix_str}{boolean_field_def.name}_boolean_filter"
            filters[boolean_key] = create_dependency_provider(boolean_provider, key=boolean_key, sync_to_thread=False)

    if choice_fields := config.get("choice_fields"):
        for choice_field_def in normalize_choice_field_types(choice_fields):
            choices_provider = create_single_param_filter_provider(
                param_name=f"{choice_field_def.name}_choices",
                query_annotation=cast("Any", Annotated)[
                    cast("Any", Optional)[cast("Any", list)[choice_field_def.type_hint]],
                    QueryParameter(name=alias_for(choice_field_def.name)),
                ],
                return_annotation=Optional[ChoicesFilter[Any]],
                builder=_make_collection_filter_builder(ChoicesFilter, choice_field_def.name),
                provider_name=f"provide_choices_filter_{choice_field_def.name}",
            )
            choices_key = f"{prefix_str}{choice_field_def.name}_choices_filter"
            filters[choices_key] = create_dependency_provider(choices_provider, key=choices_key, sync_to_thread=False)

    if filter_fields_cfg := config.get("filter_fields"):
        field_specs = resolve_filter_fields(filter_fields_cfg, model)
        field_ignore_case = bool(config["search_ignore_case"]) if "search_ignore_case" in config else True
        field_escape_wildcards = bool(config.get("search_escape_wildcards", False))

        def _litestar_field_annotation(spec: FilterFieldSpec, alias: str) -> Any:
            return Annotated[
                filter_parameter_type(spec),
                QueryParameter(name=alias),
            ]

        for rel_path, local_field, group_specs in group_filter_fields(field_specs):
            group_slug = filter_field_group_slug(rel_path, local_field)
            field_provider = create_field_filter_provider(
                group_specs,
                rel_path=rel_path,
                alias_for=alias_for,
                annotation_factory=_litestar_field_annotation,
                name=f"provide_field_filter_{group_slug}",
                ignore_case=field_ignore_case,
                escape_wildcards=field_escape_wildcards,
            )
            field_key = f"{prefix_str}field_{group_slug}_filter"
            filters[field_key] = create_dependency_provider(field_provider, key=field_key, sync_to_thread=False)

    if clean_prefix and filters:
        param_prefix = _normalize_param_prefix(clean_prefix)
        filters = {
            dep_key: _scope_filter_provider(provide, param_prefix, key=dep_key) for dep_key, provide in filters.items()
        }

    if filters and include_aggregate:
        aggregate = _create_filter_aggregate_function(config, dep_defaults, filters)
        filters_key = dep_defaults.FILTERS_DEPENDENCY_KEY
        filters[filters_key] = create_dependency_provider(aggregate, key=filters_key, sync_to_thread=False)

    return filters


def _make_collection_filter_builder(filter_cls: type[Any], field_name: str) -> Callable[[Any], Any]:
    def _build(values: Any) -> Any:
        return filter_cls(field_name=field_name, values=values) if values else None

    return _build


def _make_boolean_filter_builder(field_name: str) -> Callable[[Any], Optional[BooleanFilter]]:
    def _build(value: Any) -> Optional[BooleanFilter]:
        return BooleanFilter(field_name=field_name, value=value) if value is not None else None

    return _build


def _normalize_param_prefix(clean_prefix: str) -> str:
    ident = _PARAM_PREFIX_NON_WORD_RE.sub("_", clean_prefix).strip("_")
    return f"p_{ident}_" if ident and ident[0].isdigit() else (f"{ident}_" if ident else "scoped_")


def _scope_filter_provider(
    provide: DependencyProvider,
    param_prefix: str,
    *,
    key: Optional[str] = None,
) -> DependencyProvider:
    """Namespace a filter dependency callable's parameter names to avoid DI collisions."""
    dependency = get_provider_callable(provide)
    signature = inspect.signature(dependency)
    annotations = getattr(dependency, "__annotations__", {})
    param_map: list[tuple[str, str]] = []
    parameters: list[inspect.Parameter] = []
    scoped_annotations: dict[str, Any] = {}
    for parameter in signature.parameters.values():
        scoped_name = parameter.name if parameter.name == "request" else f"{param_prefix}{parameter.name}"
        param_map.append((parameter.name, scoped_name))
        parameters.append(parameter.replace(name=scoped_name))
        if parameter.name in annotations:
            scoped_annotations[scoped_name] = annotations[parameter.name]
    if "return" in annotations:
        scoped_annotations["return"] = annotations["return"]

    def scoped_dependency(**kwargs: Any) -> Any:
        return dependency(**{orig: kwargs[scoped] for orig, scoped in param_map})

    scoped_dependency.__name__ = f"{param_prefix}{dependency.__name__}"
    scoped_signature = inspect.Signature(parameters, return_annotation=signature.return_annotation)
    scoped_dependency.__signature__ = scoped_signature  # type: ignore[attr-defined]
    scoped_dependency.__annotations__ = scoped_annotations
    dep_key = key if key is not None else cast("str", getattr(provide, "key", scoped_dependency.__name__))
    return create_dependency_provider(scoped_dependency, key=dep_key, sync_to_thread=False)


def _create_filter_aggregate_function(
    config: FilterConfig,
    dep_defaults: DependencyDefaults = DEPENDENCY_DEFAULTS,
    providers: Optional[dict[str, DependencyProvider]] = None,
) -> Callable[..., list[FilterTypes]]:
    """Build aggregate metadata from the registered dependencies themselves.

    Preserves historical filter output order by placing pagination before ``updated_at``.
    """
    if providers is None:
        providers = _create_statement_filters(config, dep_defaults, include_aggregate=False)
    keys = list(providers)
    pagination = dep_defaults.LIMIT_OFFSET_FILTER_DEPENDENCY_KEY
    updated = dep_defaults.UPDATED_FILTER_DEPENDENCY_KEY
    if pagination in keys and updated in keys:
        keys.remove(pagination)
        keys.insert(keys.index(updated), pagination)
    parameters: list[inspect.Parameter] = []
    annotations: dict[str, Any] = {}
    for key in keys:
        annotation = NamedDependency[SkipValidation[Any]]
        parameters.append(inspect.Parameter(key, inspect.Parameter.KEYWORD_ONLY, annotation=annotation))
        annotations[key] = annotation
    filter_keys = tuple(keys)

    def provide_filters(**kwargs: Any) -> list[FilterTypes]:
        return cast("list[FilterTypes]", aggregate_filter_values(kwargs.get(key) for key in filter_keys))

    provide_filters.__signature__ = inspect.Signature(parameters, return_annotation=list[FilterTypes])  # type: ignore[attr-defined]
    provide_filters.__annotations__ = {**annotations, "return": list[FilterTypes]}
    return provide_filters

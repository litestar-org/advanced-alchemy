"""Litestar extension lazy re-exports for ``advanced_alchemy.filters``."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from advanced_alchemy.filters import (
        LIKE_ESCAPE_CHAR,
        BeforeAfter,
        BeforeAfterFilter,
        BooleanFilter,
        ChoicesFilter,
        CollectionFilter,
        ComparisonFilter,
        CursorFilter,
        CursorKey,
        CursorKeys,
        ExistsFilter,
        FilterGroup,
        FilterMap,
        FilterSet,
        FilterTypes,
        InAnyFilter,
        InCollectionFilter,
        LimitOffset,
        LimitOffsetFilter,
        LogicalOperatorMap,
        MultiFilter,
        NotExistsFilter,
        NotInCollectionFilter,
        NotInSearchFilter,
        NotNullFilter,
        NullFilter,
        OnBeforeAfter,
        OnBeforeAfterFilter,
        OrderBy,
        OrderByFilter,
        PaginationFilter,
        RelationshipFilter,
        SearchFilter,
        StatementFilter,
        StatementFilterT,
        StatementTypeT,
        escape_like_value,
        normalize_cursor_keys,
        register_cursor_type,
    )

__all__ = (
    "LIKE_ESCAPE_CHAR",
    "BeforeAfter",
    "BeforeAfterFilter",
    "BooleanFilter",
    "ChoicesFilter",
    "CollectionFilter",
    "ComparisonFilter",
    "CursorFilter",
    "CursorKey",
    "CursorKeys",
    "ExistsFilter",
    "FilterGroup",
    "FilterMap",
    "FilterSet",
    "FilterTypes",
    "InAnyFilter",
    "InCollectionFilter",
    "LimitOffset",
    "LimitOffsetFilter",
    "LogicalOperatorMap",
    "MultiFilter",
    "NotExistsFilter",
    "NotInCollectionFilter",
    "NotInSearchFilter",
    "NotNullFilter",
    "NullFilter",
    "OnBeforeAfter",
    "OnBeforeAfterFilter",
    "OrderBy",
    "OrderByFilter",
    "PaginationFilter",
    "RelationshipFilter",
    "SearchFilter",
    "StatementFilter",
    "StatementFilterT",
    "StatementTypeT",
    "escape_like_value",
    "normalize_cursor_keys",
    "register_cursor_type",
)


if not TYPE_CHECKING:

    def __getattr__(attr_name: str) -> object:
        """Lazily resolve exported attributes from ``advanced_alchemy.filters``."""
        if attr_name in __all__:
            module = importlib.import_module("advanced_alchemy.filters")
            deprecated_map: dict[str, str] = getattr(module, "_DEPRECATED_FILTER_NAMES", {})
            new_name = deprecated_map.get(attr_name)
            if new_name is not None:
                from advanced_alchemy.utils.deprecation import warn_deprecation

                warn_deprecation(
                    version="1.13.0",
                    removal_in="2.0.0",
                    deprecated_name=f"{__name__}.{attr_name}",
                    kind="import",
                    alternative=f"{__name__}.{new_name}",
                    stacklevel=3,
                )
                return getattr(module, new_name)
            value = getattr(module, attr_name)
            globals()[attr_name] = value
            return value
        msg = f"module {__name__!r} has no attribute {attr_name!r}"
        raise AttributeError(msg)


def __dir__() -> list[str]:
    """Return module attributes including lazily re-exported symbols."""
    return sorted(set(globals()).union(__all__))

"""Unit tests for statement filters, relationship filtering, and cache keys."""

from __future__ import annotations

import datetime as dt
import enum
from typing import Any, Literal, Optional, Union

import pytest
from sqlalchemy import Column, ColumnElement, ForeignKey, Integer, String, Table, create_engine, func, select
from sqlalchemy.dialects import sqlite
from sqlalchemy.dialects.postgresql.base import PGDialect
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, with_loader_criteria
from sqlalchemy.sql.elements import False_, True_

from advanced_alchemy.filters import (
    ComparisonFilter,
    ExistsFilter,
    InCollectionFilter,
    MultiFilter,
    NotExistsFilter,
    NotInCollectionFilter,
    NotInSearchFilter,
    OrderByFilter,
    RelationshipFilter,
    SearchFilter,
)
from advanced_alchemy.repository._util import _build_cache_key
from advanced_alchemy.repository.memory.base import InMemoryFilterEvaluator


class FilterUnitBase(DeclarativeBase):
    """Isolated declarative base for filter unit tests."""


post_tag_link = Table(
    "filter_unit_post_tag",
    FilterUnitBase.metadata,
    Column("post_id", ForeignKey("filter_unit_post.id"), primary_key=True),
    Column("tag_id", ForeignKey("filter_unit_tag.id"), primary_key=True),
)


class UnitAuthor(FilterUnitBase):
    """Author model for filter unit tests."""

    __tablename__ = "filter_unit_author"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    posts: Mapped[list[UnitPost]] = relationship(back_populates="author")


class UnitTag(FilterUnitBase):
    """Tag model for filter unit tests."""

    __tablename__ = "filter_unit_tag"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    deleted_at: Mapped[Optional[int]] = mapped_column(Integer, default=None, nullable=True)


class UnitPost(FilterUnitBase):
    """Post model for filter unit tests."""

    __tablename__ = "filter_unit_post"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    author_id: Mapped[int] = mapped_column(ForeignKey("filter_unit_author.id"))
    author: Mapped[UnitAuthor] = relationship(back_populates="posts")
    tags: Mapped[list[UnitTag]] = relationship(secondary=post_tag_link)


class UnitCategory(FilterUnitBase):
    """Self-referential category model for filter unit tests."""

    __tablename__ = "filter_unit_category"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("filter_unit_category.id"), nullable=True)
    parent: Mapped[Optional[UnitCategory]] = relationship(remote_side=[id], back_populates="children")
    children: Mapped[list[UnitCategory]] = relationship(back_populates="parent")


class UnitPerson(FilterUnitBase):
    """Joined-table inheritance base model."""

    __tablename__ = "filter_unit_person"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(100))
    __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "person"}


class UnitEngineer(UnitPerson):
    """Joined-table inheritance child model."""

    __tablename__ = "filter_unit_engineer"

    id: Mapped[int] = mapped_column(ForeignKey("filter_unit_person.id"), primary_key=True)
    level: Mapped[int] = mapped_column(Integer)
    gadgets: Mapped[list[UnitGadget]] = relationship(back_populates="owner")
    __mapper_args__ = {"polymorphic_identity": "engineer"}


class UnitGadget(FilterUnitBase):
    """Related model owned by a JTI subclass."""

    __tablename__ = "filter_unit_gadget"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(50))
    owner_id: Mapped[int] = mapped_column(ForeignKey("filter_unit_engineer.id"))
    owner: Mapped[UnitEngineer] = relationship(back_populates="gadgets")


class UnitCompositeParent(FilterUnitBase):
    """Parent model for composite primary key validation tests."""

    __tablename__ = "filter_unit_comp_parent"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    items: Mapped[list[UnitCompositeChild]] = relationship(back_populates="parent")


class UnitCompositeChild(FilterUnitBase):
    """Child model with a composite primary key."""

    __tablename__ = "filter_unit_comp_child"

    parent_id: Mapped[int] = mapped_column(ForeignKey("filter_unit_comp_parent.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent: Mapped[UnitCompositeParent] = relationship(back_populates="items")


@pytest.fixture
def unit_session() -> Session:
    """Create a populated SQLite in-memory session for unit filter queries."""
    engine = create_engine("sqlite:///:memory:")
    FilterUnitBase.metadata.create_all(engine)
    with Session(engine) as session:
        ada = UnitAuthor(name="Ada Lovelace")
        grace = UnitAuthor(name="Grace Hopper")
        tag_py = UnitTag(name="python")
        tag_sql = UnitTag(name="sqlalchemy")
        tag_old = UnitTag(name="retired", deleted_at=1)

        post_1 = UnitPost(title="Notes on Engine", author=ada, tags=[tag_py, tag_sql])
        post_2 = UnitPost(title="Compiler Alchemy", author=grace, tags=[tag_sql, tag_old])
        post_3 = UnitPost(title="Untagged Draft", author=grace, tags=[])

        root = UnitCategory(name="Root")
        sub = UnitCategory(name="Sub", parent=root)
        other = UnitCategory(name="Other")
        leaf = UnitCategory(name="Leaf", parent=other)

        eng_1 = UnitEngineer(name="Ada", level=5, gadgets=[UnitGadget(label="Scope")])
        eng_2 = UnitEngineer(name="Bob", level=2, gadgets=[UnitGadget(label="Meter")])

        session.add_all(
            [ada, grace, tag_py, tag_sql, tag_old, post_1, post_2, post_3, root, sub, other, leaf, eng_1, eng_2]
        )
        session.commit()
        return session


@pytest.mark.parametrize(
    ("search_filter", "expected_titles"),
    [
        (SearchFilter(UnitPost.title, "Alchemy"), ["Compiler Alchemy"]),
        (SearchFilter({UnitPost.title}, "engine", ignore_case=True), ["Notes on Engine"]),
        (NotInSearchFilter(UnitPost.title, "Alchemy"), ["Notes on Engine", "Untagged Draft"]),
    ],
)
def test_search_filter_with_instrumented_attribute(
    unit_session: Session,
    search_filter: SearchFilter,
    expected_titles: list[str],
) -> None:
    """SearchFilter and NotInSearchFilter accept InstrumentedAttribute references."""
    stmt = search_filter.append_to_statement(select(UnitPost), UnitPost)
    titles = sorted(row.title for row in unit_session.scalars(stmt).all())
    assert titles == expected_titles


def test_comparison_filter_iendswith(unit_session: Session) -> None:
    """ComparisonFilter iendswith matches suffix case-insensitively."""
    stmt = ComparisonFilter("title", "iendswith", "alchemy").append_to_statement(select(UnitPost), UnitPost)
    assert [row.title for row in unit_session.scalars(stmt).all()] == ["Compiler Alchemy"]

    non_match = ComparisonFilter("title", "iendswith", "Compiler").append_to_statement(select(UnitPost), UnitPost)
    assert unit_session.scalars(non_match).all() == []


@pytest.mark.parametrize("operator", ["startswith", "endswith"])
@pytest.mark.parametrize("value", [None, True, False])
def test_comparison_filter_escape_wildcards_preserves_invalid_value_error(operator: str, value: Optional[bool]) -> None:
    """Escaping wildcards preserves SQLAlchemy's error for non-string values."""
    statement_filter = ComparisonFilter("title", operator, value, escape_wildcards=True)

    with pytest.raises(ArgumentError):
        statement_filter.append_to_statement(select(UnitPost), UnitPost)


def test_collection_and_not_in_collection_relationship_parity(unit_session: Session) -> None:
    """InCollectionFilter and NotInCollectionFilter handle relationships symmetrically."""
    tag_py = unit_session.scalars(select(UnitTag).where(UnitTag.name == "python")).one()

    in_stmt = InCollectionFilter(UnitPost.tags, [tag_py.id]).append_to_statement(select(UnitPost), UnitPost)
    assert [row.title for row in unit_session.scalars(in_stmt).all()] == ["Notes on Engine"]

    empty_stmt = InCollectionFilter(UnitPost.tags, []).append_to_statement(select(UnitPost), UnitPost)
    assert unit_session.scalars(empty_stmt).all() == []

    not_in_stmt = NotInCollectionFilter(UnitPost.tags, [tag_py.id]).append_to_statement(select(UnitPost), UnitPost)
    assert sorted(row.title for row in unit_session.scalars(not_in_stmt).all()) == [
        "Compiler Alchemy",
        "Untagged Draft",
    ]

    empty_not_in_stmt = NotInCollectionFilter(UnitPost.tags, []).append_to_statement(select(UnitPost), UnitPost)
    assert len(unit_session.scalars(empty_not_in_stmt).all()) == 3


def test_not_in_collection_filter_prefer_any_excludes_every_value() -> None:
    """With ``prefer_any`` NOT IN compiles to ``!= ALL``: ``!= ANY`` keeps a row that matches one of the values."""
    pg_dialect = PGDialect()  # type: ignore[no-untyped-call]
    in_sql = str(
        InCollectionFilter(field_name="name", values=["a", "b"])
        .append_to_statement(select(UnitTag), UnitTag, prefer_any=True)
        .compile(dialect=pg_dialect)
    )
    not_in_sql = str(
        NotInCollectionFilter(field_name="name", values=["a", "b"])
        .append_to_statement(select(UnitTag), UnitTag, prefer_any=True)
        .compile(dialect=pg_dialect)
    )
    assert "= ANY" in in_sql
    assert "!= ALL" in not_in_sql or "<> ALL" in not_in_sql
    assert "ANY" not in not_in_sql


class _UnitColor(enum.Enum):
    RED = "red"


@pytest.mark.parametrize(
    ("field_name", "values", "array_form"),
    [
        ("name", ["a", "b"], True),
        ("id", [1, 2], True),
        ("id", ["1", "2"], False),
        ("name", [_UnitColor.RED], False),
    ],
)
def test_collection_filter_prefer_any_needs_array_bindable_values(
    field_name: str, values: list[Any], array_form: bool
) -> None:
    """``prefer_any`` keeps IN / NOT IN for values the array parameter cannot bind without type processing."""
    pg_dialect = PGDialect()  # type: ignore[no-untyped-call]
    in_sql = str(
        InCollectionFilter(field_name=field_name, values=values)
        .append_to_statement(select(UnitTag), UnitTag, prefer_any=True)
        .compile(dialect=pg_dialect)
    )
    not_in_sql = str(
        NotInCollectionFilter(field_name=field_name, values=values)
        .append_to_statement(select(UnitTag), UnitTag, prefer_any=True)
        .compile(dialect=pg_dialect)
    )
    assert ("= ANY" in in_sql) is array_form
    assert ("ALL" in not_in_sql) is array_form
    assert ("NOT IN" in not_in_sql) is not array_form


@pytest.mark.parametrize("filter_cls", [InCollectionFilter, NotInCollectionFilter])
def test_collection_filter_relationship_composite_pk_raises(filter_cls: type[InCollectionFilter[int]]) -> None:
    """Relationship targets with composite primary keys raise ValueError."""
    with pytest.raises(ValueError, match="composite primary keys"):
        filter_cls(field_name="items", values=[1]).append_to_statement(
            select(UnitCompositeParent),
            UnitCompositeParent,
        )


def test_relationship_filter_self_referential_retains_inner_from(unit_session: Session) -> None:
    """Self-referential RelationshipFilter aliases the inner FROM table cleanly."""
    stmt_attr = RelationshipFilter(
        UnitCategory.children,
        [ComparisonFilter(UnitCategory.name, "eq", "Sub")],
    ).append_to_statement(select(UnitCategory), UnitCategory)
    sql = str(stmt_attr.compile(dialect=sqlite.dialect()))
    assert "FROM filter_unit_category AS filter_unit_category_1" in sql
    assert [row.name for row in unit_session.scalars(stmt_attr).all()] == ["Root"]

    stmt_expr = RelationshipFilter(
        UnitCategory.children,
        [UnitCategory.name == "Leaf"],
    ).append_to_statement(select(UnitCategory), UnitCategory)
    assert [row.name for row in unit_session.scalars(stmt_expr).all()] == ["Other"]


def test_relationship_filter_multihop_jti_and_loader_criteria(unit_session: Session) -> None:
    """Multi-hop, JTI, and loader criteria subqueries compile and filter accurately."""
    multi_hop_stmt = RelationshipFilter(
        (UnitAuthor.posts, UnitPost.tags),
        [ComparisonFilter(UnitTag.name, "eq", "python")],
    ).append_to_statement(select(UnitAuthor), UnitAuthor)
    assert [row.name for row in unit_session.scalars(multi_hop_stmt).all()] == ["Ada Lovelace"]

    negated_stmt = RelationshipFilter(UnitPost.tags, negate=True).append_to_statement(select(UnitPost), UnitPost)
    assert [row.title for row in unit_session.scalars(negated_stmt).all()] == ["Untagged Draft"]

    jti_stmt = RelationshipFilter(
        UnitEngineer.gadgets,
        [UnitGadget.label == "Scope"],
    ).append_to_statement(select(UnitEngineer), UnitEngineer)
    compiled_sql = str(jti_stmt.compile())
    assert "EXISTS" in compiled_sql
    assert [row.name for row in unit_session.scalars(jti_stmt).all()] == ["Ada"]

    def _tag_is_active(cls: type[UnitTag]) -> ColumnElement[bool]:
        return cls.deleted_at.is_(None)

    criteria_stmt = select(UnitPost).options(with_loader_criteria(UnitTag, _tag_is_active, include_aliases=True))
    filtered_stmt = RelationshipFilter(UnitPost.tags, [UnitTag.name == "retired"]).append_to_statement(
        criteria_stmt,
        UnitPost,
    )
    assert unit_session.scalars(filtered_stmt).all() == []


@pytest.mark.parametrize(
    "leaf_filter",
    [
        ComparisonFilter(func.lower(UnitTag.name), "eq", "python"),
        SearchFilter(func.lower(UnitTag.name), "python"),
    ],
)
def test_relationship_filter_expression_fields(
    unit_session: Session, leaf_filter: ComparisonFilter | SearchFilter
) -> None:
    """Expression fields match only tags belonging to the correlated post."""
    statement = RelationshipFilter(UnitPost.tags, [leaf_filter]).append_to_statement(select(UnitPost), UnitPost)
    assert [post.title for post in unit_session.scalars(statement)] == ["Notes on Engine"]


def test_relationship_filter_self_referential_expression(unit_session: Session) -> None:
    """Expression adaptation preserves the outer side of a self join."""
    statement = RelationshipFilter(
        UnitCategory.children, [ComparisonFilter(func.lower(UnitCategory.name), "eq", "sub")]
    ).append_to_statement(select(UnitCategory), UnitCategory)
    assert [category.name for category in unit_session.scalars(statement)] == ["Root"]


def test_relationship_filter_validation_errors() -> None:
    """RelationshipFilter validates empty paths, unrelated owners, and invalid identifiers."""
    with pytest.raises(ValueError, match="at least one relationship hop"):
        RelationshipFilter((), []).append_to_statement(select(UnitPost), UnitPost)

    with pytest.raises(ValueError, match="does not belong to model"):
        RelationshipFilter(UnitAuthor.posts, []).append_to_statement(select(UnitPost), UnitPost)

    with pytest.raises(ValueError, match="Invalid relationship name"):
        RelationshipFilter("tags; DROP TABLE", []).append_to_statement(select(UnitPost), UnitPost)


def test_multifilter_relationship_allowlist_and_depth_guards() -> None:
    """MultiFilter validates relationship names against allowed_relationships and max_relationship_depth."""
    disallowed = MultiFilter(
        filters={"and_": [{"type": "relationship", "relationship": "author", "filters": []}]},
        allowed_relationships={"tags"},
    )
    with pytest.raises(ValueError, match="not permitted"):
        disallowed.append_to_statement(select(UnitPost), UnitPost)

    too_deep = MultiFilter(
        filters={
            "and_": [
                {
                    "type": "relationship",
                    "relationship": "posts",
                    "filters": [{"type": "relationship", "relationship": "tags", "filters": []}],
                }
            ]
        },
        max_relationship_depth=1,
    )
    with pytest.raises(ValueError, match="exceeds maximum allowed depth"):
        too_deep.append_to_statement(select(UnitAuthor), UnitAuthor)

    allowed = MultiFilter(
        filters={
            "and_": [
                {
                    "type": "relationship",
                    "relationship": "tags",
                    "filters": [{"type": "collection", "field_name": "name", "values": ["python"]}],
                }
            ]
        },
        allowed_relationships={"tags"},
        max_relationship_depth=2,
    )
    stmt = allowed.append_to_statement(select(UnitPost), UnitPost)
    assert "EXISTS" in str(stmt.compile(dialect=sqlite.dialect()))


def test_build_cache_key_relationship_filter_handling() -> None:
    """Cache keys are deterministic for StatementFilter trees and None when raw expressions are nested."""
    key_a = _build_cache_key(
        model_name="UnitPost",
        version_token="v1",
        method="list",
        filters=[RelationshipFilter(UnitPost.tags, [ComparisonFilter(UnitTag.name, "eq", "python")])],
        kwargs={},
        order_by=None,
        execution_options={},
        uniquify=False,
    )
    key_b = _build_cache_key(
        model_name="UnitPost",
        version_token="v1",
        method="list",
        filters=[RelationshipFilter(UnitPost.tags, [ComparisonFilter(UnitTag.name, "eq", "python")])],
        kwargs={},
        order_by=None,
        execution_options={},
        uniquify=False,
    )
    key_other = _build_cache_key(
        model_name="UnitPost",
        version_token="v1",
        method="list",
        filters=[RelationshipFilter(UnitPost.tags, [ComparisonFilter(UnitTag.name, "eq", "rust")])],
        kwargs={},
        order_by=None,
        execution_options={},
        uniquify=False,
    )
    assert key_a is not None
    assert key_a == key_b
    assert key_a != key_other

    raw_key = _build_cache_key(
        model_name="UnitPost",
        version_token="v1",
        method="list",
        filters=[RelationshipFilter(UnitPost.tags, [UnitTag.name == "python"])],
        kwargs={},
        order_by=None,
        execution_options={},
        uniquify=False,
    )
    assert raw_key is None


@pytest.mark.parametrize(
    ("model_cls", "field_name", "sort_order", "nulls", "expected_tokens"),
    [
        (UnitPost, "author.name", "asc", None, ("filter_unit_author", "name", "ASC")),
        (UnitPost, "author.name", "desc", "last", ("filter_unit_author", "name", "DESC", "NULLS LAST")),
        (UnitCategory, "parent.parent.name", "asc", "first", ("filter_unit_category", "name", "ASC", "NULLS FIRST")),
    ],
)
def test_order_by_dotted_relationship_compiles_correlated_subquery(
    model_cls: type[FilterUnitBase],
    field_name: str,
    sort_order: Literal["asc", "desc"],
    nulls: Optional[Literal["first", "last"]],
    expected_tokens: tuple[str, ...],
) -> None:
    """Verify dotted relationship paths compile to correlated scalar subqueries in OrderByFilter."""
    stmt = OrderByFilter(field_name=field_name, sort_order=sort_order, nulls=nulls).append_to_statement(
        select(model_cls), model_cls
    )
    sql = str(stmt.compile(dialect=sqlite.dialect()))
    assert "ORDER BY (SELECT " in sql
    for token in expected_tokens:
        assert token in sql


def test_order_by_dotted_relationship_executes_sqlite() -> None:
    """Execute OrderByFilter across to-one and multi-hop self-referential paths on SQLite."""
    engine = create_engine("sqlite:///:memory:")
    FilterUnitBase.metadata.create_all(engine)

    with Session(engine) as session:
        ada = UnitAuthor(id=1, name="Ada")
        zed = UnitAuthor(id=2, name="Zed")
        post_z = UnitPost(id=1, title="Zed Post", author=zed)
        post_a = UnitPost(id=2, title="Ada Post", author=ada)
        root = UnitCategory(id=1, name="Root")
        mid = UnitCategory(id=2, name="Mid", parent=root)
        leaf = UnitCategory(id=3, name="Leaf", parent=mid)
        session.add_all([ada, zed, post_z, post_a, root, mid, leaf])
        session.commit()

        asc_posts = (
            session.execute(
                OrderByFilter(field_name="author.name", sort_order="asc").append_to_statement(
                    select(UnitPost), UnitPost
                )
            )
            .scalars()
            .all()
        )
        assert [p.title for p in asc_posts] == ["Ada Post", "Zed Post"]

        desc_posts = (
            session.execute(
                OrderByFilter(field_name="author.name", sort_order="desc").append_to_statement(
                    select(UnitPost), UnitPost
                )
            )
            .scalars()
            .all()
        )
        assert [p.title for p in desc_posts] == ["Zed Post", "Ada Post"]

        multi_hop = (
            session.execute(
                OrderByFilter(field_name="name", sort_order="asc").append_to_statement(
                    OrderByFilter(field_name="parent.parent.name", sort_order="asc", nulls="first").append_to_statement(
                        select(UnitCategory), UnitCategory
                    ),
                    UnitCategory,
                )
            )
            .scalars()
            .all()
        )
        assert [c.name for c in multi_hop] == ["Mid", "Root", "Leaf"]


@pytest.mark.parametrize(
    ("model_cls", "field_name", "match"),
    [
        (UnitAuthor, "posts.title", "single-valued"),
        (UnitPost, "missing.name", "not found"),
        (UnitPost, "author.missing.name", "not found"),
        (UnitPost, "author.posts.title", "single-valued"),
        (UnitPost, "author..name", "Invalid relationship order path"),
    ],
)
def test_order_by_dotted_relationship_rejects_invalid_paths(
    model_cls: type[FilterUnitBase],
    field_name: str,
    match: str,
) -> None:
    """Ensure collection or malformed relationship paths fail early in OrderByFilter."""
    with pytest.raises(ValueError, match=match):
        OrderByFilter(field_name=field_name, sort_order="asc").append_to_statement(select(model_cls), model_cls)


@pytest.mark.parametrize(
    ("allowed_fields", "filters"),
    [
        (
            {"title"},
            {
                "and_": [
                    {"type": "collection", "field_name": "title", "values": ["Ada Post"]},
                    {"type": "limit_offset", "limit": 10, "offset": 0},
                ]
            },
        ),
        (
            {"title", "author.name"},
            {
                "and_": [
                    {"type": "search", "field_name": ["title", "author.name"], "value": "Ada"},
                    {"type": "order_by", "field_name": "author.name", "sort_order": "asc"},
                    {
                        "type": "relationship",
                        "relationship": "author",
                        "filters": [{"type": "collection", "field_name": "name", "values": ["Ada"]}],
                    },
                ]
            },
        ),
        (
            {"author.posts.tags.name"},
            {
                "and_": [
                    {
                        "type": "relationship",
                        "relationship": ["author", "posts", "tags"],
                        "filters": [{"type": "not_in_search", "field_name": {"name"}, "value": "draft"}],
                    }
                ]
            },
        ),
    ],
)
def test_multi_filter_allowed_fields_permits_allowlisted_paths(
    allowed_fields: set[str],
    filters: dict[str, object],
) -> None:
    """Ensure MultiFilter accepts root, dotted, multi-field search, and pagination nodes on allowlisted fields."""
    multi = MultiFilter(filters=filters, allowed_fields=allowed_fields)
    groups = multi._build_root_groups()
    assert len(groups) == 1
    stmt = multi.append_to_statement(select(UnitPost), UnitPost)
    compiled = str(stmt.compile(dialect=sqlite.dialect()))
    assert "FROM filter_unit_post" in compiled


@pytest.mark.parametrize(
    ("allowed_fields", "filters", "match"),
    [
        (
            {"title"},
            {"and_": [{"type": "collection", "field_name": "author_id", "values": [1]}]},
            "not permitted by allowed_fields",
        ),
        (
            {"title"},
            {
                "and_": [
                    {
                        "type": "relationship",
                        "relationship": "author",
                        "filters": [{"type": "collection", "field_name": "title", "values": ["x"]}],
                    }
                ]
            },
            "author.title",
        ),
        (
            {"title"},
            {"and_": [{"type": "search", "field_name": ["title", "author_id"], "value": "x"}]},
            "author_id",
        ),
        (
            {"title"},
            {"and_": [{"type": "not_in_search", "field_name": {"title", "author_id"}, "value": "x"}]},
            "author_id",
        ),
        (
            {"title"},
            {"and_": [{"type": "search", "field_name": [], "value": "x"}]},
            "cannot be empty",
        ),
        (
            {"title"},
            {"and_": [{"type": "exists", "values": [UnitPost.id == 1]}]},
            "not permitted when allowed_fields is set",
        ),
        (
            {"title"},
            {"and_": [{"type": "not_exists", "values": [UnitPost.id == 1]}]},
            "not permitted when allowed_fields is set",
        ),
        (
            {"title"},
            {"and_": [{"type": "filter_group", "logical_operator": None, "filters": []}]},
            "not permitted when allowed_fields is set",
        ),
        (
            {"title"},
            {"and_": [{"type": "collection", "field_name": UnitPost.title, "values": ["Ada"]}]},
            "not permitted when allowed_fields is set",
        ),
        (
            {"title"},
            {"and_": [{"type": "search", "field_name": [UnitPost.title], "value": "Ada"}]},
            "not permitted when allowed_fields is set",
        ),
    ],
)
def test_multi_filter_allowed_fields_rejects_disallowed_or_raw_nodes(
    allowed_fields: set[str],
    filters: dict[str, object],
    match: str,
) -> None:
    """Ensure MultiFilter rejects unallowed fields, subquery filters, and raw expressions."""
    multi = MultiFilter(filters=filters, allowed_fields=allowed_fields, strict=True)
    with pytest.raises(ValueError, match=match):
        multi.append_to_statement(select(UnitPost), UnitPost)


def _nested_logical_tree(depth: int) -> dict[str, object]:
    """Build a logical ``and_`` chain nested ``depth`` levels deep."""
    tree: dict[str, object] = {"and_": [{"type": "collection", "field_name": "title", "values": ["Ada Post"]}]}
    for _ in range(depth - 1):
        tree = {"and_": [tree]}
    return tree


@pytest.mark.parametrize(
    ("depth", "max_depth", "should_raise"),
    [
        (2, 2, False),
        (3, 2, True),
        (10, 10, False),
        (11, 10, True),
        (12, None, False),
    ],
)
def test_multi_filter_max_depth_logical_groups(
    depth: int,
    max_depth: Optional[int],
    should_raise: bool,
) -> None:
    """Ensure MultiFilter enforces max_depth across nested logical groups and allows disabling with None."""
    multi = MultiFilter(filters=_nested_logical_tree(depth), max_depth=max_depth)
    if should_raise:
        with pytest.raises(ValueError, match="exceeds maximum allowed depth"):
            multi.append_to_statement(select(UnitPost), UnitPost)
    else:
        stmt = multi.append_to_statement(select(UnitPost), UnitPost)
        assert "FROM filter_unit_post" in str(stmt.compile(dialect=sqlite.dialect()))


def test_multi_filter_max_depth_counts_empty_groups_and_relationship_hops() -> None:
    """Ensure empty nested groups and multi-hop relationship filters cannot bypass max_depth."""
    deep_empty = MultiFilter(filters={"and_": [{"and_": [{"and_": []}]}]}, max_depth=2)
    with pytest.raises(ValueError, match="exceeds maximum allowed depth"):
        deep_empty.append_to_statement(select(UnitPost), UnitPost)

    deep_rel = MultiFilter(
        filters={
            "and_": [
                {
                    "type": "relationship",
                    "relationship": ["author", "posts"],
                    "filters": [{"type": "collection", "field_name": "title", "values": ["x"]}],
                }
            ]
        },
        max_depth=2,
    )
    with pytest.raises(ValueError, match="exceeds maximum allowed depth"):
        deep_rel.append_to_statement(select(UnitPost), UnitPost)


@pytest.mark.parametrize(
    ("filters", "expected_exc", "match"),
    [
        ({"xor_": []}, ValueError, "Unsupported logical operator"),
        ({"and_": "not_a_list"}, TypeError, "must be a list"),
        ({"and_": ["bad"]}, TypeError, "must be a dictionary"),
        ({"and_": [{}]}, ValueError, "requires a string 'type' field"),
        ({"and_": [{"type": "unknown", "field_name": "title"}]}, ValueError, "Unsupported filter type"),
        ({"and_": [{"type": "collection", "unexpected": 1}]}, TypeError, "unexpected"),
        ({"and_": [{"and_": [], "or_": []}]}, ValueError, "multiple logical operators"),
        ({"and_": [{"and_": [], "extra": 1}]}, ValueError, "mix logical operators"),
    ],
)
def test_multi_filter_strict_vs_permissive_mode(
    filters: dict[str, object],
    expected_exc: type[Exception],
    match: str,
) -> None:
    """Ensure strict=True raises on malformed input while strict=False skips it silently."""
    permissive = MultiFilter(filters=filters, strict=False)
    assert permissive._build_root_groups() == []

    strict_filter = MultiFilter(filters=filters, strict=True)
    with pytest.raises(expected_exc, match=match):
        strict_filter._build_root_groups()


@pytest.mark.parametrize(
    ("filter_kwargs", "expected_exc", "match"),
    [
        (
            {
                "filters": {"and_": [{"type": "collection", "field_name": "author_id", "values": [1]}]},
                "allowed_fields": {"title"},
            },
            ValueError,
            "not permitted by allowed_fields",
        ),
        (
            {
                "filters": _nested_logical_tree(3),
                "max_depth": 2,
            },
            ValueError,
            "exceeds maximum allowed depth",
        ),
        (
            {
                "filters": {"bad_op": []},
                "strict": True,
            },
            ValueError,
            "Unsupported logical operator",
        ),
    ],
)
def test_multi_filter_in_memory_parity_validation(
    filter_kwargs: dict[str, Any],
    expected_exc: type[Exception],
    match: str,
) -> None:
    """Ensure InMemoryFilterEvaluator.filter_multi enforces the same MultiFilter validation rules."""
    multi = MultiFilter(**filter_kwargs)
    with pytest.raises(expected_exc, match=match):
        InMemoryFilterEvaluator.filter_multi([], multi)


def test_multi_filter_in_memory_applies_validated_filters() -> None:
    """Ensure InMemoryFilterEvaluator.filter_multi evaluates validated MultiFilter trees cleanly."""
    author_ada = UnitAuthor(id=1, name="Ada")
    author_zed = UnitAuthor(id=2, name="Zed")
    posts = [
        UnitPost(id=1, title="Ada Post", author_id=1, author=author_ada, tags=[]),
        UnitPost(id=2, title="Zed Post", author_id=2, author=author_zed, tags=[]),
    ]
    multi = MultiFilter(
        filters={
            "and_": [
                {"type": "collection", "field_name": "title", "values": ["Ada Post", "Zed Post"]},
                {
                    "type": "relationship",
                    "relationship": "author",
                    "filters": [{"type": "collection", "field_name": "name", "values": ["Ada"]}],
                },
            ]
        },
        allowed_relationships={"author"},
        allowed_fields={"title", "author.name"},
        strict=True,
    )
    matched = InMemoryFilterEvaluator.filter_multi(posts, multi)
    assert [p.title for p in matched] == ["Ada Post"]


@pytest.mark.parametrize("filter_cls", [ExistsFilter, NotExistsFilter])
def test_exists_filter_propagates_missing_table_error(
    filter_cls: type[Union[ExistsFilter, NotExistsFilter]],
) -> None:
    """Ensure ExistsFilter and NotExistsFilter raise via append_to_statement when model lacks __table__."""

    class ModelWithoutTable:
        pass

    statement_filter = filter_cls(values=[UnitPost.author_id == UnitAuthor.id])
    with pytest.raises(AttributeError):
        statement_filter.append_to_statement(select(UnitAuthor), ModelWithoutTable)  # type: ignore[arg-type]


@pytest.mark.parametrize("filter_cls", [ExistsFilter, NotExistsFilter])
def test_exists_filter_propagates_invalid_table_error(
    filter_cls: type[Union[ExistsFilter, NotExistsFilter]],
) -> None:
    """Ensure ExistsFilter and NotExistsFilter raise via append_to_statement when model.__table__ cannot be correlated."""

    class ModelWithInvalidTable:
        __table__ = "not_a_table"

    statement_filter = filter_cls(values=[UnitPost.author_id == UnitAuthor.id])
    with pytest.raises(ArgumentError):
        statement_filter.append_to_statement(select(UnitAuthor), ModelWithInvalidTable)  # type: ignore[arg-type]


@pytest.mark.parametrize("filter_cls", [ExistsFilter, NotExistsFilter])
def test_exists_filter_propagates_invalid_condition_error(
    filter_cls: type[Union[ExistsFilter, NotExistsFilter]],
) -> None:
    """Ensure ExistsFilter and NotExistsFilter raise on non-SQLAlchemy condition values."""
    statement_filter = filter_cls(values=[object()])  # type: ignore[list-item]
    with pytest.raises(ArgumentError):
        statement_filter.append_to_statement(select(UnitAuthor), UnitAuthor)


def test_exists_and_not_exists_filter_execute_against_sqlite(unit_session: Session) -> None:
    """Verify ExistsFilter and NotExistsFilter filter rows accurately on real SQLite queries."""
    with_post = UnitAuthor(name="With Post")
    without_post = UnitAuthor(name="Without Post")
    unit_session.add_all([with_post, without_post])
    unit_session.flush()
    unit_session.add(UnitPost(title="Published", author_id=with_post.id))
    unit_session.commit()

    exists_stmt = ExistsFilter(values=[UnitPost.author_id == UnitAuthor.id]).append_to_statement(
        select(UnitAuthor).where(UnitAuthor.id.in_([with_post.id, without_post.id])), UnitAuthor
    )
    not_exists_stmt = NotExistsFilter(values=[UnitPost.author_id == UnitAuthor.id]).append_to_statement(
        select(UnitAuthor).where(UnitAuthor.id.in_([with_post.id, without_post.id])), UnitAuthor
    )

    assert [a.name for a in unit_session.scalars(exists_stmt).all()] == ["With Post"]
    assert [a.name for a in unit_session.scalars(not_exists_stmt).all()] == ["Without Post"]


def test_exists_filter_empty_values_returns_constant_boolean() -> None:
    """Ensure empty values return false() for ExistsFilter and true() for NotExistsFilter."""
    exists_clause = ExistsFilter(values=[]).get_exists_clause(UnitAuthor)
    not_exists_clause = NotExistsFilter(values=[]).get_exists_clause(UnitAuthor)

    assert isinstance(exists_clause, False_)
    assert isinstance(not_exists_clause, True_)


def test_comparison_filter_dateeq_live_sqlite_and_dialect_casts() -> None:
    """ComparisonFilter(operator='dateeq') works on Date, DateTime, DateTimeUTC, and compiles _DateCast."""
    from sqlalchemy import Date, DateTime
    from sqlalchemy.dialects import oracle, postgresql

    from advanced_alchemy.filters import _DateCast
    from advanced_alchemy.repository import SQLAlchemySyncRepository
    from advanced_alchemy.types import DateTimeUTC

    class _Base(DeclarativeBase):
        pass

    class _Event(_Base):
        __tablename__ = "dateeq_events"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        day: Mapped[dt.date] = mapped_column(Date)
        naive_ts: Mapped[dt.datetime] = mapped_column(DateTime)
        utc_ts: Mapped[dt.datetime] = mapped_column(DateTimeUTC(timezone=True))

    class _EventRepo(SQLAlchemySyncRepository[_Event]):
        model_type = _Event

    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            repo = _EventRepo(session=session)
            repo.add_many(
                [
                    _Event(
                        id=1,
                        day=dt.date(2026, 1, 12),
                        naive_ts=dt.datetime(2026, 1, 12, 0, 0, 0),
                        utc_ts=dt.datetime(2026, 1, 12, 0, 0, 0, tzinfo=dt.timezone.utc),
                    ),
                    _Event(
                        id=2,
                        day=dt.date(2026, 1, 12),
                        naive_ts=dt.datetime(2026, 1, 12, 23, 59, 59),
                        utc_ts=dt.datetime(2026, 1, 12, 23, 59, 59, tzinfo=dt.timezone.utc),
                    ),
                    _Event(
                        id=3,
                        day=dt.date(2026, 1, 13),
                        naive_ts=dt.datetime(2026, 1, 13, 0, 0, 0),
                        utc_ts=dt.datetime(2026, 1, 13, 0, 0, 0, tzinfo=dt.timezone.utc),
                    ),
                ],
                auto_commit=True,
            )

            for field in ("day", "naive_ts", "utc_ts"):
                for target in (
                    dt.date(2026, 1, 12),
                    dt.datetime(2026, 1, 12, 15, 30, tzinfo=dt.timezone.utc),
                    "2026-01-12",
                ):
                    got = repo.get_many(ComparisonFilter(field, "dateeq", target))
                    assert sorted(e.id for e in got) == [1, 2], (field, target)

            # dt.date.max boundary must not raise OverflowError
            assert repo.get_many(ComparisonFilter("utc_ts", "dateeq", dt.date.max)) == []

            # _DateCast compiles across dialects and generates a cache key
            cast_expr = _DateCast(_Event.naive_ts)
            stmt = select(_Event.id).where(cast_expr == dt.date(2026, 1, 12))
            assert stmt._generate_cache_key() is not None  # pyright: ignore[reportPrivateUsage]
            assert "DATE(" in str(cast_expr.compile(dialect=sqlite.dialect()))
            assert "TRUNC(" in str(cast_expr.compile(dialect=oracle.dialect()))  # type: ignore[no-untyped-call]
            assert "CAST(" in str(cast_expr.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
    finally:
        engine.dispose()


def test_dateeq_normalizes_non_utc_aware_datetimes_and_core_table_correlation() -> None:
    """dateeq normalizes non-UTC aware datetimes for DateTimeUTC and _correlate_subquery handles Core Table."""
    from advanced_alchemy.filters import _correlate_subquery  # pyright: ignore[reportPrivateUsage]
    from advanced_alchemy.types import DateTimeUTC

    class _Base(DeclarativeBase):
        pass

    class _UtcEvent(_Base):
        __tablename__ = "utc_dateeq_events"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        ts: Mapped[dt.datetime] = mapped_column(DateTimeUTC(timezone=True))

    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            # 2026-01-12T20:00:00Z == 2026-01-13T01:00:00+05:00
            session.add(_UtcEvent(id=1, ts=dt.datetime(2026, 1, 12, 20, 0, tzinfo=dt.timezone.utc)))
            session.add(_UtcEvent(id=2, ts=dt.datetime(2026, 1, 13, 2, 0, tzinfo=dt.timezone.utc)))
            session.commit()

            aware_plus_5 = dt.datetime(2026, 1, 13, 1, 0, tzinfo=dt.timezone(dt.timedelta(hours=5)))
            f_dt = ComparisonFilter(field_name="ts", operator="dateeq", value=aware_plus_5)
            f_iso = ComparisonFilter(field_name="ts", operator="dateeq", value="2026-01-13T01:00:00+05:00")
            assert [r.id for r in session.scalars(f_dt.append_to_statement(select(_UtcEvent), _UtcEvent))] == [1]
            assert [r.id for r in session.scalars(f_iso.append_to_statement(select(_UtcEvent), _UtcEvent))] == [1]

        # Core Table correlation should not crash with AttributeError
        core_table = _UtcEvent.__table__
        correlated = _correlate_subquery(select(1).where(core_table.c["id"] == 1), core_table)
        assert core_table in correlated._correlate  # pyright: ignore[reportPrivateUsage]
    finally:
        engine.dispose()


def test_exists_and_not_exists_filter_aliased_and_jti_correlation() -> None:
    """ExistsFilter and NotExistsFilter correlate aliased models, JTI subclasses, and aliased JTI subclasses."""
    from sqlalchemy.orm import aliased

    class _Base(DeclarativeBase):
        pass

    class _Employee(_Base):
        __tablename__ = "corr_emp"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        kind: Mapped[str] = mapped_column(String(20))
        name: Mapped[str] = mapped_column(String(50))
        __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "emp"}

    class _Engineer(_Employee):
        __tablename__ = "corr_eng"
        id: Mapped[int] = mapped_column(ForeignKey("corr_emp.id"), primary_key=True)
        lang: Mapped[str] = mapped_column(String(20))
        __mapper_args__ = {"polymorphic_identity": "eng"}

    class _Task(_Base):
        __tablename__ = "corr_task"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        owner_id: Mapped[int] = mapped_column(Integer)
        owner_name: Mapped[str] = mapped_column(String(50))

    engine = create_engine("sqlite:///:memory:")
    _Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            session.add_all(
                [
                    _Engineer(id=1, name="Ada", lang="py"),
                    _Engineer(id=2, name="Bob", lang="rs"),
                    _Task(id=10, owner_id=1, owner_name="Ada"),
                ]
            )
            session.commit()

            # 1. JTI subclass correlating on both child PK and parent column
            stmt_jti = ExistsFilter(
                values=[_Task.owner_id == _Engineer.id, _Task.owner_name == _Engineer.name]
            ).append_to_statement(select(_Engineer), _Engineer)
            assert [e.id for e in session.scalars(stmt_jti)] == [1]

            stmt_jti_not = NotExistsFilter(
                values=[_Task.owner_id == _Engineer.id, _Task.owner_name == _Engineer.name]
            ).append_to_statement(select(_Engineer), _Engineer)
            assert [e.id for e in session.scalars(stmt_jti_not)] == [2]

            # 2. Aliased model
            emp_alias = aliased(_Employee)
            stmt_alias = ExistsFilter(values=[_Task.owner_id == emp_alias.id]).append_to_statement(
                select(emp_alias),
                emp_alias,  # type: ignore[arg-type]
            )
            assert [e.id for e in session.scalars(stmt_alias)] == [1]

            # 3. Aliased JTI subclass
            eng_alias = aliased(_Engineer)
            stmt_jti_alias = ExistsFilter(
                values=[_Task.owner_id == eng_alias.id, _Task.owner_name == eng_alias.name]
            ).append_to_statement(select(eng_alias), eng_alias)  # type: ignore[arg-type]
            assert [e.id for e in session.scalars(stmt_jti_alias)] == [1]
    finally:
        engine.dispose()


def test_can_bind_as_array_type_decorator_and_none_safety() -> None:
    """can_bind_as_array rejects TypeDecorators (except GUID) and all-None/empty inputs."""
    import uuid

    from advanced_alchemy.filters._base import can_bind_as_array
    from advanced_alchemy.types import GUID, DateTimeUTC, EncryptedString

    sample_uuid = uuid.uuid4()
    assert can_bind_as_array([sample_uuid], GUID()) is True
    assert can_bind_as_array(["secret"], EncryptedString(key="k")) is False
    assert can_bind_as_array([dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)], DateTimeUTC()) is False
    assert can_bind_as_array([None], Integer()) is False
    assert can_bind_as_array([None, None], String()) is False
    assert can_bind_as_array([], Integer()) is False
    assert can_bind_as_array([1, None, 2], Integer()) is True


def test_can_bind_as_array_rejects_custom_guid_process_bind_param() -> None:
    """can_bind_as_array() rejects GUID subclasses that override process_bind_param."""
    import uuid

    from advanced_alchemy.filters._base import can_bind_as_array
    from advanced_alchemy.types import GUID

    class _PlainGUIDSub(GUID):
        cache_ok = True

    class _CustomBindGUID(GUID):
        cache_ok = True

        def process_bind_param(self, value: Any, dialect: Any) -> Any:
            return super().process_bind_param(value, dialect)

    sample = [uuid.uuid4()]
    assert can_bind_as_array(sample, GUID()) is True
    assert can_bind_as_array(sample, _PlainGUIDSub()) is True
    assert can_bind_as_array(sample, _CustomBindGUID()) is False

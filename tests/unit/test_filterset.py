"""Native FilterSet query contracts."""

from typing import Annotated, Any, Optional, Union, cast
from unittest.mock import MagicMock

import pytest
from sqlalchemy import ColumnElement, ForeignKey, create_engine, event, func, inspect, select
from sqlalchemy.ext.associationproxy import AssociationProxy, association_proxy
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, raiseload, relationship, selectinload

from advanced_alchemy.exceptions import ImproperConfigurationError
from advanced_alchemy.filters import (
    ComparisonFilter,
    FilterSet,
    FilterTypes,
    LimitOffsetFilter,
    RelationshipFilter,
    StatementFilter,
)
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository
from advanced_alchemy.repository.memory import SQLAlchemySyncMockRepository


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "filterset_customer"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    orders: Mapped[list["Order"]] = relationship()
    order_statuses: AssociationProxy[list[str]] = association_proxy("orders", "status")


class Order(Base):
    __tablename__ = "filterset_order"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey(Customer.id))
    status: Mapped[str]
    price: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)
    items: Mapped[list["Item"]] = relationship()


class Item(Base):
    __tablename__ = "filterset_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey(Order.id))
    price: Mapped[int]


class CustomerFilters(FilterSet[Customer]):
    filter_fields = {"orders.status": {"eq"}, "orders.price": {"ge", "le"}, "name": {"contains"}}
    sort_fields = {"name"}
    search_fields = {"name", "orders.status"}

    def filter_named(self, value: str) -> ComparisonFilter:
        return ComparisonFilter(field_name="name", operator="eq", value=value)


def test_native_definition_and_parameters() -> None:
    assert CustomerFilters.model_type is Customer
    assert {s.param_name for s in CustomerFilters.parameter_specs()} >= {
        "orders__price__ge",
        "orders__price__le",
        "named",
    }
    assert CustomerFilters().to_statement_filters() == []
    with pytest.raises(ValueError, match="Unknown"):
        CustomerFilters(name__typo="x")


def test_independent_fields_and_grouped_range() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                Customer(
                    id=1,
                    name="outside",
                    orders=[Order(id=1, status="paid", price=5), Order(id=2, status="unpaid", price=30)],
                ),
                Customer(
                    id=2,
                    name="inside",
                    orders=[Order(id=3, status="paid", price=5), Order(id=4, status="unpaid", price=15)],
                ),
            ]
        )
        session.commit()
        filters = CustomerFilters(orders__status__eq="paid", orders__price__ge=10, orders__price__le=20)
        stmt = select(Customer)
        for filter_ in filters.to_statement_filters():
            stmt = filter_.append_to_statement(stmt, Customer)
        assert [v.id for v in session.scalars(stmt)] == [2]
        assert len(filters.load) == 1
    engine.dispose()


def test_custom_and_search_filters() -> None:
    assert CustomerFilters(named="bob").to_statement_filters()[0].value == "bob"
    assert "EXISTS" in str(CustomerFilters(search="paid").append_to_statement(select(Customer), Customer))


def test_invalid_declared_path() -> None:
    with pytest.raises(ImproperConfigurationError):

        class Bad(FilterSet[Customer]):
            filter_fields = {"orders.no_such_field": {"eq"}}

        Bad.parameter_specs()


def test_explicit_pagination_and_sort() -> None:
    class Paged(CustomerFilters):
        config = {"pagination_type": "limit_offset", "pagination_size": 10}

    filters = Paged(page=2, orderBy="-name").to_statement_filters()
    page = next(f for f in filters if isinstance(f, LimitOffsetFilter))
    assert (page.offset, page.limit) == (10, 10)
    with pytest.raises(ValueError, match="sort"):
        Paged(orderBy="orders__price").to_statement_filters()


def test_deep_bounds_and_independent_shared_prefixes() -> None:
    class Deep(FilterSet[Customer]):
        filter_fields = {"orders.status": {"eq"}, "orders.items.price": {"ge", "le"}}

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                Customer(
                    id=1,
                    name="outside",
                    orders=[Order(id=1, status="paid", price=0, items=[Item(id=1, price=5), Item(id=2, price=30)])],
                ),
                Customer(
                    id=2,
                    name="inside",
                    orders=[
                        Order(id=2, status="paid", price=0, items=[]),
                        Order(id=3, status="unpaid", price=0, items=[Item(id=3, price=15)]),
                    ],
                ),
            ]
        )
        session.commit()
        filters = Deep(orders__status__eq="paid", orders__items__price__ge=10, orders__items__price__le=20)
        assert [v.id for v in session.scalars(filters.append_to_statement(select(Customer), Customer))] == [2]
        assert ("orders", "items") in filters._active_relationship_paths()
    engine.dispose()


def test_proxy_alias_and_bad_suffix() -> None:
    class Proxy(FilterSet[Customer]):
        filter_fields = {"order_statuses": {"eq"}}

    spec = Proxy.parameter_specs()[0]
    assert (spec.param_name, spec.rel_path, spec.leaf_field) == ("order_statuses__eq", ("orders",), "status")
    assert isinstance(Proxy(order_statuses__eq="paid").to_statement_filters()[0], RelationshipFilter)
    with pytest.raises(ImproperConfigurationError):

        class Bad(FilterSet[Customer]):
            filter_fields = {"order_statuses.typo": {"eq"}}

        Bad.parameter_specs()


def test_false_zero_and_hook_none() -> None:
    class Typed(FilterSet[Order]):
        filter_fields = {"active": {"eq"}, "price": {"ge"}}

        def filter_enabled(self, value: bool) -> None:
            return None

    filters = Typed(active__eq=False, price__ge=0, enabled=False).to_statement_filters()
    assert [f.value for f in filters] == [False, 0]


def test_auto_loading_can_be_disabled() -> None:
    class NoLoad(CustomerFilters):
        auto_load = False

    assert NoLoad(orders__status__eq="paid").load == []


def test_explicit_model_and_string_search_configuration() -> None:
    class Explicit(FilterSet):
        model_type = Customer
        config = {"search": "name"}

    assert Explicit(search="bob").to_statement_filters()


def test_scalar_selects_do_not_get_entity_loading_options() -> None:
    filters = CustomerFilters(orders__status__eq="paid")
    assert "EXISTS" in str(filters.append_to_statement(select(Customer.id), Customer))
    assert "count" in str(filters.append_to_statement(select(func.count(Customer.id)), Customer))


def test_custom_hook_compiles_once() -> None:
    calls = []

    class Hook(FilterSet[Customer]):
        def filter_name(self, value: str) -> ComparisonFilter:
            calls.append(value)
            return ComparisonFilter(field_name="name", operator="eq", value=value)

    value = Hook(name="alice")
    value.to_statement_filters()
    value.to_statement_filters()
    assert calls == ["alice"]


def test_default_related_ordering_infers_loading() -> None:
    class Related(FilterSet[Customer]):
        sort_fields = {"orders.status"}

    with pytest.raises(ImproperConfigurationError):
        Related()

    class Ordered(FilterSet[Order]):
        sort_fields = {"customer.name"}
        config = {"sort_field": "customer.name"}

    Order.customer = relationship(Customer, overlaps="orders")
    filters = Ordered()
    assert ("customer",) in filters._active_relationship_paths()
    assert len(filters.load) == 1


def test_invalid_configuration_and_custom_results() -> None:
    with pytest.raises(ImproperConfigurationError, match="mapped model"):
        FilterSet()
    with pytest.raises(ImproperConfigurationError, match="Invalid field path"):

        class BadPath(FilterSet[Customer]):
            filter_fields = {"orders..status": {"eq"}}

        BadPath()
    with pytest.raises(ImproperConfigurationError, match="one typed value"):

        class BadHook(FilterSet[Customer]):
            def filter_bad(self) -> None:
                return None

        BadHook()
    with pytest.raises(ImproperConfigurationError, match="annotate"):

        class Untyped(FilterSet[Customer]):
            def filter_bad(self, value) -> None:  # type: ignore[no-untyped-def]
                return None

        Untyped()
    with pytest.raises(ValueError, match="must return"):

        class WrongReturn(FilterSet[Customer]):
            def filter_bad(self, value: bool) -> bool:
                return value

        WrongReturn(bad=True)


def test_custom_sql_and_class_pagination_options() -> None:
    class SQL(FilterSet[Customer]):
        pagination_type = "limit_offset"
        pagination_size = 5

        def filter_name(self, value: str) -> ColumnElement[bool]:
            return Customer.name == value

    assert "name" in str(SQL(name="alice").append_to_statement(select(Customer), Customer))
    with pytest.raises(ValueError, match="positive"):
        SQL(page=0)
    with pytest.raises(ValueError, match="No sort"):
        SQL(orderBy=[])
    with pytest.raises(ValueError, match="does not match"):
        SQL().append_to_statement(select(Order), Order)


@pytest.mark.parametrize("default", [["name"], {"name"}])
def test_default_sort_shorthands(default: Union[list[str], set[str]]) -> None:
    class DefaultSort(FilterSet[Customer]):
        config = {"sort_field": default}

    filter_ = DefaultSort().to_statement_filters()[0]
    assert filter_.field_name == "name"
    assert filter_.sort_order == "desc"


def test_pagination_max_size_config_and_class_attr() -> None:
    class CappedViaConfig(CustomerFilters):
        config = {"pagination_type": "limit_offset", "pagination_max_size": 10}

    class CappedViaAttr(CustomerFilters):
        pagination_type = "limit_offset"
        pagination_size = 5
        pagination_max_size: Optional[int] = 10

    class OverriddenToUnbounded(CappedViaAttr):
        pagination_max_size = None

    default_limit = next(f.limit for f in CappedViaConfig().to_statement_filters() if isinstance(f, LimitOffsetFilter))
    assert default_limit == 10

    at_limit = next(
        f.limit for f in CappedViaConfig(pageSize=10).to_statement_filters() if isinstance(f, LimitOffsetFilter)
    )
    assert at_limit == 10

    attr_default = next(f.limit for f in CappedViaAttr().to_statement_filters() if isinstance(f, LimitOffsetFilter))
    assert attr_default == 5

    with pytest.raises(ValueError, match="exceeds maximum allowed size 10"):
        CappedViaConfig(pageSize=11)

    with pytest.raises(ValueError, match="exceeds maximum allowed size 10"):
        CappedViaAttr(page_size=11)

    unbounded_limit = next(
        f.limit for f in OverriddenToUnbounded(pageSize=100).to_statement_filters() if isinstance(f, LimitOffsetFilter)
    )
    assert unbounded_limit == 100


@pytest.mark.parametrize(
    ("cfg", "match"),
    [
        ({"pagination_type": "limit_offset", "pagination_max_size": 0}, "pagination_max_size"),
        ({"pagination_type": "limit_offset", "pagination_max_size": -1}, "pagination_max_size"),
        ({"pagination_type": "limit_offset", "pagination_max_size": True}, "pagination_max_size"),
        ({"pagination_type": "limit_offset", "pagination_max_size": "10"}, "pagination_max_size"),
        ({"pagination_type": "limit_offset", "pagination_size": 20, "pagination_max_size": 10}, "cannot exceed"),
    ],
)
def test_pagination_max_size_invalid_config_raises(cfg: dict[str, object], match: str) -> None:
    class BadPaged(FilterSet[Customer]):
        config = cfg  # type: ignore[assignment]

    with pytest.raises(ImproperConfigurationError, match=match):
        BadPaged()


def test_filterset_ordering_strips_whitespace_tokens() -> None:
    """Whitespace around comma-separated orderBy tokens is stripped cleanly."""
    from advanced_alchemy.filters import OrderByFilter

    class _OrderedFS(FilterSet[Customer]):
        config = {"sort_fields": ("name", "id")}

    fs = _OrderedFS(orderBy=" name , -id ")
    order_filters = [f for f in fs.to_statement_filters() if isinstance(f, OrderByFilter)]
    assert [(f.field_name, f.sort_order) for f in order_filters] == [("name", "asc"), ("id", "desc")]


class _IntegrationBase(DeclarativeBase):
    pass


class _IntCustomer(_IntegrationBase):
    __tablename__ = "filterset_customer"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    orders: Mapped[list["_IntOrder"]] = relationship()


class _IntOrder(_IntegrationBase):
    __tablename__ = "filterset_order"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey(_IntCustomer.id))
    price: Mapped[int]
    items: Mapped[list["_IntLineItem"]] = relationship()


class _IntLineItem(_IntegrationBase):
    __tablename__ = "filterset_line_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey(_IntOrder.id))
    name: Mapped[str]


class _IntCustomers(FilterSet[_IntCustomer]):
    filter_fields = {"orders.price": {"ge", "le"}, "name": {"eq"}}
    sort_fields = ("id",)
    search_fields = ("name",)
    config = {"pagination_type": "limit_offset", "pagination_size": 1}


class _IntCustomerRepository(SQLAlchemySyncRepository[_IntCustomer]):
    pass


def _seed_int_customers() -> list[_IntCustomer]:
    return [
        _IntCustomer(
            id=i, name=f"customer{i}", orders=[_IntOrder(id=i * 10, price=15), _IntOrder(id=i * 10 + 1, price=30)]
        )
        for i in range(1, 4)
    ]


@pytest.fixture
def filterset_int_session() -> Any:
    engine = create_engine("sqlite://")
    _IntegrationBase.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(_seed_int_customers())
        session.commit()
        yield session
    engine.dispose()


def test_native_count_pagination_and_complete_collections(filterset_int_session: Session) -> None:
    repo = _IntCustomerRepository(session=filterset_int_session)
    filters = _IntCustomers(orders__price__ge=10, orders__price__le=20, orderBy=["id"], page=2)
    rows, count = repo.get_many_and_count(filters)
    assert count == 3
    assert [row.id for row in rows] == [2]
    assert sorted(order.price for order in rows[0].orders) == [15, 30]
    assert repo.count(filters) == 3
    assert repo.exists(filters)
    assert repo.get_one(filters, id=1).id == 1


def test_auto_loading_batches_and_explicit_override(filterset_int_session: Session) -> None:
    engine = filterset_int_session.get_bind()
    calls = []

    def record(*args: Any) -> None:
        calls.append(1)

    event.listen(engine, "before_cursor_execute", record)
    try:
        filters = _IntCustomers(orders__price__ge=10, pageSize=20)
        rows = _IntCustomerRepository(session=filterset_int_session).get_many(filters)
        assert len(rows) == 3
        assert all("orders" not in inspect(row).unloaded for row in rows)
        assert len(calls) == 2
        assert sum(len(row.orders) for row in rows) == 6
        assert len(calls) == 2
        filterset_int_session.expunge_all()
        rows = _IntCustomerRepository(session=filterset_int_session).get_many(
            filters, load=[raiseload(_IntCustomer.orders)]
        )
        assert "orders" in inspect(rows[0]).unloaded
        with pytest.raises(Exception, match="lazy='raise'"):
            _ = rows[0].orders
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_explicit_loader_criteria_survive(filterset_int_session: Session) -> None:
    rows = _IntCustomerRepository(session=filterset_int_session).get_many(
        _IntCustomers(orders__price__ge=10), load=[selectinload(_IntCustomer.orders.and_(_IntOrder.price > 20))]
    )
    assert [order.price for order in rows[0].orders] == [30]


def test_mock_count_pagination_matches_sql(filterset_int_session: Session) -> None:
    class MockRepository(SQLAlchemySyncMockRepository[_IntCustomer]):
        pass

    MockRepository.__database_clear__()
    repo = MockRepository(session=MagicMock(spec=Session))
    try:
        repo.add_many(_seed_int_customers())
        filters = _IntCustomers(orders__price__ge=10, orders__price__le=20, orderBy=["id"], page=2)
        rows, count = repo.get_many_and_count(filters)
        assert ([row.id for row in rows], count) == ([2], 3)
    finally:
        MockRepository.__database_clear__()


async def test_async_repository_uses_same_load_and_count() -> None:
    class AsyncRepository(SQLAlchemyAsyncRepository[_IntCustomer]):
        pass

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(_IntegrationBase.metadata.create_all)
        async with AsyncSession(engine) as session:
            session.add_all(_seed_int_customers())
            await session.commit()
            rows, count = await AsyncRepository(session=session).get_many_and_count(_IntCustomers(orders__price__ge=10))
            assert count == 3
            assert len(rows[0].orders) == 2
    finally:
        await engine.dispose()


def test_fastapi_filterset_dependency_parses_dunder_and_openapi() -> None:
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from advanced_alchemy.extensions.fastapi.providers import provide_filters

    dependency = provide_filters(_IntCustomers)
    app = FastAPI()

    @app.get("/")
    def endpoint(filters: Annotated[list[FilterSet[_IntCustomer]], Depends(dependency)]) -> dict[str, Any]:
        return {
            "count": len(filters),
            "type": type(filters[0]).__name__,
            "pagination": next(f.limit for f in filters[0].to_statement_filters() if isinstance(f, LimitOffsetFilter)),
        }

    with TestClient(app) as client:
        response = client.get("/", params={"orders__price__ge": "10", "pageSize": "2"})
        assert response.status_code == 200, response.text
        assert response.json() == {"count": 1, "type": "_IntCustomers", "pagination": 2}
        assert "orders__price__ge" in {
            p["name"] for p in client.get("/openapi.json").json()["paths"]["/"]["get"]["parameters"]
        }
        assert client.get("/", params={"orders__price__ge": "bad"}).status_code == 422


def test_litestar_filterset_dependency_parses_dunder() -> None:
    from litestar import Litestar, get
    from litestar.di import NamedDependency
    from litestar.params import SkipValidation
    from litestar.testing import TestClient

    from advanced_alchemy.extensions.litestar.providers import create_filter_dependencies

    @get("/", sync_to_thread=False)
    def endpoint(filters: NamedDependency[SkipValidation[list[FilterTypes]]]) -> dict[str, Any]:
        return {"type": type(filters[0]).__name__}

    app = Litestar([endpoint], dependencies=create_filter_dependencies(_IntCustomers))
    with TestClient(app) as client:
        response = client.get("/", params={"orders__price__ge": "10"})
        assert response.status_code == 200, response.text
        assert response.json() == {"type": "_IntCustomers"}
        assert client.get("/", params={"orders__price__ge": "bad"}).status_code == 400


def test_scalar_count_has_no_inferred_loader_options(filterset_int_session: Session) -> None:
    statements = []

    def record(connection: Any, clause: Any, multiparams: Any, params: Any, options: Any) -> None:
        statements.append(clause)

    engine = filterset_int_session.get_bind()
    event.listen(engine, "before_execute", record)
    try:
        assert _IntCustomerRepository(session=filterset_int_session).count(_IntCustomers(orders__price__ge=10)) == 3
        assert len(statements) == 1
        assert not getattr(statements[0], "_with_options", ())
    finally:
        event.remove(engine, "before_execute", record)


@pytest.mark.parametrize("repo_kind", ["sql", "mock"])
def test_wrong_model_is_rejected_for_sql_and_mock(filterset_int_session: Session, repo_kind: str) -> None:
    class Wrong(FilterSet[_IntOrder]):
        filter_fields = {"price": {"ge"}}

    class MockRepository(SQLAlchemySyncMockRepository[_IntCustomer]):
        pass

    repo: Any = (
        _IntCustomerRepository(session=filterset_int_session)
        if repo_kind == "sql"
        else MockRepository(session=MagicMock(spec=Session))
    )
    with pytest.raises(ValueError, match="model does not match"):
        repo.get_many(Wrong(price__ge=10))


def test_mssql_composite_paging_keeps_user_order_first() -> None:
    from sqlalchemy import ForeignKeyConstraint
    from sqlalchemy.dialects.mssql import dialect

    from advanced_alchemy.repository._util import _filterset_loader_options

    class CompositeRoot(_IntegrationBase):
        __tablename__ = "filterset_composite_root"
        id_a: Mapped[int] = mapped_column(primary_key=True)
        id_b: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        children: Mapped[list["CompositeChild"]] = relationship()

    class CompositeChild(_IntegrationBase):
        __tablename__ = "filterset_composite_child"
        id: Mapped[int] = mapped_column(primary_key=True)
        root_a: Mapped[int]
        root_b: Mapped[int]
        score: Mapped[int]
        __table_args__ = (ForeignKeyConstraint(["root_a", "root_b"], [CompositeRoot.id_a, CompositeRoot.id_b]),)

    class CompositeFilters(FilterSet[CompositeRoot]):
        filter_fields = {"children.score": {"ge"}}
        sort_fields = ("name",)

    filters = CompositeFilters(children__score__ge=1, orderBy=["name"])
    statement = select(CompositeRoot)
    for filter_ in filters.to_statement_filters():
        assert isinstance(filter_, StatementFilter)
        statement = filter_.append_to_statement(statement, CompositeRoot)
    statement = LimitOffsetFilter(limit=2, offset=1).append_to_statement(statement, CompositeRoot)
    mssql_dialect = cast("Any", dialect)()
    statement = _filterset_loader_options(statement, [filters], mssql_dialect, paginated=True)
    compiled = str(statement.compile(dialect=mssql_dialect))
    assert (
        "ORDER BY filterset_composite_root.name ASC, filterset_composite_root.id_a, filterset_composite_root.id_b"
        in compiled
    )
    strategies = [
        getattr(entry, "strategy", ())
        for option in getattr(statement, "_with_options", ())
        for entry in getattr(option, "context", ())
    ]
    assert (("lazy", "subquery"),) in strategies


def test_service_group_filterset_dependency_scopes_members() -> None:
    from litestar import Litestar, get
    from litestar.di import NamedDependency
    from litestar.params import SkipValidation
    from litestar.testing import TestClient

    from advanced_alchemy.extensions.litestar.providers import create_service_dependencies
    from advanced_alchemy.service import ServiceGroup, SQLAlchemySyncRepositoryService

    class CustomerService(SQLAlchemySyncRepositoryService[_IntCustomer]):
        pass

    class Group(ServiceGroup):
        customers: CustomerService

    dependencies = create_service_dependencies(Group, "group", filters={"customers": _IntCustomers})

    @get("/", sync_to_thread=False)
    def endpoint(customers_filters: NamedDependency[SkipValidation[list[FilterSet[_IntCustomer]]]]) -> dict[str, Any]:
        return {"type": type(customers_filters[0]).__name__}

    with TestClient(
        Litestar([endpoint], dependencies=dependencies, signature_namespace={"Session": Session, "Group": Group})
    ) as client:
        response = client.get("/", params={"customers_orders__price__ge": "10"})
        assert response.status_code == 200, response.text
        assert response.json() == {"type": "_IntCustomers"}
        assert client.get("/", params={"customersOrderBy": "unknown"}).status_code == 400
        assert client.get("/", params={"customersPageSize": "0"}).status_code == 400
        parameters = client.get("/schema/openapi.json").json()["paths"]["/"]["get"]["parameters"]
        aliases = {parameter["name"] for parameter in parameters}
        assert {"customersOrderBy", "customersSearchString", "customersPageSize"} <= aliases


def test_nested_wildcard_overrides_inferred_descendants(filterset_int_session: Session) -> None:
    class NestedFilters(FilterSet[_IntCustomer]):
        filter_fields = {"orders.items.name": {"eq"}}

    filterset_int_session.add(_IntLineItem(id=1, order_id=10, name="widget"))
    filterset_int_session.commit()
    rows = _IntCustomerRepository(session=filterset_int_session).get_many(
        NestedFilters(orders__items__name__eq="widget"), load=[selectinload(_IntCustomer.orders).raiseload("*")]
    )
    assert len(rows) == 1
    assert "orders" not in inspect(rows[0]).unloaded
    with pytest.raises(Exception, match="lazy='raise'"):
        _ = rows[0].orders[0].items


@pytest.mark.parametrize("values", [{"name__eq": "customer1"}, {"orders__price__ge": 10}])
def test_mssql_default_pagination_has_primary_key_order(values: dict[str, Any]) -> None:
    from sqlalchemy.dialects.mssql import dialect

    from advanced_alchemy.repository._util import _filterset_loader_options

    filters = _IntCustomers(**values)
    statement = select(_IntCustomer)
    for filter_ in filters.to_statement_filters():
        assert isinstance(filter_, StatementFilter)
        statement = filter_.append_to_statement(statement, _IntCustomer)
    mssql_dialect = cast("Any", dialect)()
    statement = _filterset_loader_options(statement, [filters], mssql_dialect, paginated=True)
    compiled = str(statement.compile(dialect=mssql_dialect))
    assert "ROW_NUMBER() OVER (ORDER BY filterset_customer.id)" in compiled


def _extract_numeric_bounds(schema: dict[str, Any]) -> tuple[Any, Any]:
    if "minimum" in schema or "maximum" in schema:
        return schema.get("minimum"), schema.get("maximum")
    for key in ("anyOf", "oneOf"):
        for variant in schema.get(key, []):
            if "minimum" in variant or "maximum" in variant:
                return variant.get("minimum"), variant.get("maximum")
    return None, None


def test_filterset_pagination_max_size_litestar_and_fastapi() -> None:
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient as FastAPITestClient
    from litestar import Litestar, get
    from litestar.di import NamedDependency
    from litestar.openapi.config import OpenAPIConfig
    from litestar.params import SkipValidation
    from litestar.testing import TestClient as LitestarTestClient

    from advanced_alchemy.extensions.fastapi.providers import provide_filters
    from advanced_alchemy.extensions.litestar.providers import create_filter_dependencies

    class CappedCustomers(FilterSet[_IntCustomer]):
        filter_fields = {"name": {"eq"}}
        config = {"pagination_type": "limit_offset", "pagination_max_size": 5}

    fastapi_dep = provide_filters(CappedCustomers)
    fastapi_app = FastAPI()

    @fastapi_app.get("/")
    def fastapi_endpoint(filters: Annotated[list[FilterSet[_IntCustomer]], Depends(fastapi_dep)]) -> dict[str, int]:
        limit = next(f.limit for f in filters[0].to_statement_filters() if isinstance(f, LimitOffsetFilter))
        return {"limit": limit}

    with FastAPITestClient(fastapi_app) as client:
        assert client.get("/", params={"pageSize": "5"}).json() == {"limit": 5}
        assert client.get("/").json() == {"limit": 5}
        assert client.get("/", params={"pageSize": "6"}).status_code == 422
        assert client.get("/", params={"pageSize": "0"}).status_code == 422
        assert client.get("/", params={"currentPage": "0"}).status_code == 422
        params = {p["name"]: p["schema"] for p in client.get("/openapi.json").json()["paths"]["/"]["get"]["parameters"]}
        assert _extract_numeric_bounds(params["pageSize"]) == (1, 5)
        assert _extract_numeric_bounds(params["currentPage"]) == (1, None)

    @get("/", sync_to_thread=False)
    def litestar_endpoint(filters: NamedDependency[SkipValidation[list[FilterTypes]]]) -> dict[str, int]:
        limit = next(f.limit for f in filters[0].to_statement_filters() if isinstance(f, LimitOffsetFilter))  # type: ignore[union-attr]
        return {"limit": limit}

    litestar_app = Litestar(
        [litestar_endpoint],
        dependencies=create_filter_dependencies(CappedCustomers),
        openapi_config=OpenAPIConfig(title="Test", version="1.0.0", path="/schema"),
    )
    with LitestarTestClient(litestar_app) as litestar_client:
        assert litestar_client.get("/", params={"pageSize": "5"}).json() == {"limit": 5}
        assert litestar_client.get("/").json() == {"limit": 5}
        assert litestar_client.get("/", params={"pageSize": "6"}).status_code == 400
        assert litestar_client.get("/", params={"pageSize": "0"}).status_code == 400
        assert litestar_client.get("/", params={"currentPage": "0"}).status_code == 400
        params = {
            p["name"]: p["schema"]
            for p in litestar_client.get("/schema/openapi.json").json()["paths"]["/"]["get"]["parameters"]
        }
        assert _extract_numeric_bounds(params["pageSize"]) == (1, 5)
        assert _extract_numeric_bounds(params["currentPage"]) == (1, None)


def test_filterset_subclass_plans_stay_isolated_and_empty_fast_path() -> None:
    """Verify subclass overrides isolate cached plans and empty FilterSet compilation succeeds."""

    class ParentFilters(FilterSet[Customer]):
        filter_fields = {"name": {"eq"}}
        config = {"pagination_type": "limit_offset", "pagination_max_size": 10}

    class ChildFilters(ParentFilters):
        filter_fields = {"name": {"eq"}, "orders.price": {"ge"}}
        config = {"pagination_type": "limit_offset", "pagination_max_size": 25}

    class UnboundedFilters(FilterSet[Customer]):
        filter_fields = {"name": {"eq"}}

    assert UnboundedFilters().to_statement_filters() == []
    with pytest.raises(ValueError, match="Unknown filter parameters"):
        UnboundedFilters(unknown__eq="x")

    assert {s.param_name for s in ParentFilters.parameter_specs()} == {"name__eq"}
    assert {s.param_name for s in ChildFilters.parameter_specs()} == {"name__eq", "orders__price__ge"}
    assert ChildFilters(pageSize=20).to_statement_filters()
    with pytest.raises(ValueError, match="exceeds maximum allowed size 10"):
        ParentFilters(pageSize=20)


def test_filterset_plan_and_path_caches_multithreaded_contention() -> None:
    """Locked FilterSet plan and resolved-path weak caches stay consistent under concurrent reads/writes."""
    import concurrent.futures

    from advanced_alchemy.filters._filterset import _resolved_path  # pyright: ignore[reportPrivateUsage]

    class ConcurrentCustomerFilters(FilterSet[Customer]):
        filter_fields = {"name": {"eq"}, "orders.price": {"ge"}}

    def _worker(_idx: int) -> bool:
        plan = ConcurrentCustomerFilters._plan()  # pyright: ignore[reportPrivateUsage]
        resolved = _resolved_path(Customer, "orders.price")
        return bool(plan.specs) and resolved == "orders.price"

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(64)))

    assert all(results)

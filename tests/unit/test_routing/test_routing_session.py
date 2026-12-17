"""Unit tests for routing sessions.

Tests the session classes that implement read/write routing via get_bind().
"""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Delete, Engine, Insert, Integer, MetaData, String, Table, Update, select, text
from sqlalchemy.orm import Mapped, mapped_column

from advanced_alchemy.base import UUIDAuditBase
from advanced_alchemy.config.routing import RoutingConfig
from advanced_alchemy.operations import MergeStatement
from advanced_alchemy.repository import SQLAlchemySyncRepository
from advanced_alchemy.routing import RoutingSyncSessionMaker
from advanced_alchemy.routing.context import (
    force_primary_var,
    reset_routing_context,
    stick_to_primary_var,
)
from advanced_alchemy.routing.selectors import EngineSelector, RoundRobinSelector
from advanced_alchemy.routing.session import RoutingSyncSession


@pytest.fixture
def mock_primary_engine() -> Engine:
    """Create a mock primary engine."""
    engine = MagicMock(name="primary_engine")
    engine.url = "postgresql://primary:5432/db"
    return engine


@pytest.fixture
def mock_replica_engines() -> list[Engine]:
    """Create mock replica engines."""
    engines: list[Engine] = []
    for i in range(2):
        engine: Engine = MagicMock(name=f"replica_engine_{i}")
        setattr(engine, "url", f"postgresql://replica{i}:5432/db")
        engines.append(engine)
    return engines


@pytest.fixture
def mock_replica_selector(mock_replica_engines: list[Engine]) -> RoundRobinSelector[Engine]:
    """Create a mock replica selector."""
    return RoundRobinSelector(mock_replica_engines)


@pytest.fixture
def routing_config() -> RoutingConfig:
    """Create a default routing config."""
    return RoutingConfig(
        primary_connection_string="postgresql://primary:5432/db",
        read_replicas=["postgresql://replica:5432/db"],
    )


@pytest.fixture
def routing_session(
    mock_primary_engine: Engine,
    mock_replica_selector: RoundRobinSelector[Engine],
    routing_config: RoutingConfig,
) -> RoutingSyncSession:
    """Create a routing session for testing."""
    reset_routing_context()

    selectors: dict[str, EngineSelector[Engine]] = {routing_config.read_group: mock_replica_selector}
    return RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=routing_config,
    )


def test_routing_session_initialization(
    mock_primary_engine: Engine,
    mock_replica_selector: RoundRobinSelector[Engine],
    routing_config: RoutingConfig,
) -> None:
    """Test RoutingSyncSession initialization."""
    selectors: dict[str, EngineSelector[Engine]] = {routing_config.read_group: mock_replica_selector}
    session = RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=routing_config,
    )

    assert session._default_engine is mock_primary_engine
    assert session._selectors[routing_config.read_group] is mock_replica_selector
    assert session._routing_config is routing_config


def test_get_bind_routes_select_to_replica(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """Test that SELECT queries route to replica."""
    stmt = select(1)

    engine = routing_session.get_bind(clause=stmt)

    assert engine in mock_replica_engines


def test_get_bind_routes_insert_to_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that INSERT queries route to primary."""
    stmt = MagicMock(spec=Insert)
    stmt._execution_options = {}

    engine = routing_session.get_bind(clause=stmt)

    assert engine is mock_primary_engine


def test_get_bind_routes_update_to_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that UPDATE queries route to primary."""
    stmt = MagicMock(spec=Update)
    stmt._execution_options = {}

    engine = routing_session.get_bind(clause=stmt)

    assert engine is mock_primary_engine


def test_get_bind_routes_delete_to_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that DELETE queries route to primary."""
    stmt = MagicMock(spec=Delete)
    stmt._execution_options = {}

    engine = routing_session.get_bind(clause=stmt)

    assert engine is mock_primary_engine


def test_get_bind_sticky_after_write(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that reads stick to primary after a write."""
    insert_stmt = MagicMock(spec=Insert)
    insert_stmt._execution_options = {}
    routing_session.get_bind(clause=insert_stmt)

    select_stmt = select(1)
    engine = routing_session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_respects_force_primary_context(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that force_primary context variable forces primary for reads."""
    force_primary_var.set(True)

    select_stmt = select(1)
    engine = routing_session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_with_routing_disabled(
    mock_primary_engine: Engine,
    mock_replica_selector: RoundRobinSelector[Engine],
) -> None:
    """Test that all queries use primary when routing is disabled."""
    config = RoutingConfig(
        primary_connection_string="postgresql://primary:5432/db",
        read_replicas=["postgresql://replica:5432/db"],
        enabled=False,
    )

    selectors: dict[str, EngineSelector[Engine]] = {config.read_group: mock_replica_selector}
    session = RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=config,
    )

    select_stmt = select(1)
    engine = session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_when_flushing_uses_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that queries during flush use primary."""
    routing_session._flushing = True

    select_stmt = select(1)
    engine = routing_session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_for_update_uses_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that SELECT FOR UPDATE uses primary."""
    select_stmt = select(1).with_for_update()

    engine = routing_session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_for_update_nowait_uses_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that SELECT FOR UPDATE NOWAIT uses primary."""
    select_stmt = select(1).with_for_update(nowait=True)

    engine = routing_session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_for_update_skip_locked_uses_primary(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """Test that SELECT FOR UPDATE SKIP LOCKED uses primary."""
    select_stmt = select(1).with_for_update(skip_locked=True)

    engine = routing_session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_no_replicas_falls_back_to_primary(
    mock_primary_engine: Engine,
) -> None:
    """Test that reads fall back to primary when no replicas are configured."""
    config = RoutingConfig(
        primary_connection_string="postgresql://primary:5432/db",
        read_replicas=[],
    )

    selector: RoundRobinSelector[Engine] = RoundRobinSelector([])

    selectors: dict[str, EngineSelector[Engine]] = {config.read_group: selector}

    session = RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=config,
    )

    select_stmt = select(1)
    engine = session.get_bind(clause=select_stmt)

    assert engine is mock_primary_engine


def test_get_bind_round_robin_through_replicas(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """Test that reads cycle through replicas in round-robin fashion."""
    select_stmt = select(1)

    engine1 = routing_session.get_bind(clause=select_stmt)
    assert engine1 is mock_replica_engines[0]

    engine2 = routing_session.get_bind(clause=select_stmt)
    assert engine2 is mock_replica_engines[1]

    engine3 = routing_session.get_bind(clause=select_stmt)
    assert engine3 is mock_replica_engines[0]


def test_commit_resets_stickiness(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """Test that commit resets sticky-to-primary state."""
    insert_stmt = MagicMock(spec=Insert)
    insert_stmt._execution_options = {}
    routing_session.get_bind(clause=insert_stmt)

    assert stick_to_primary_var.get() is True

    routing_session.commit()

    assert stick_to_primary_var.get() is False

    select_stmt = select(1)
    engine = routing_session.get_bind(clause=select_stmt)
    assert engine in mock_replica_engines


def test_commit_no_reset_when_disabled(
    mock_primary_engine: Engine,
    mock_replica_selector: RoundRobinSelector[Engine],
) -> None:
    """Test that commit doesn't reset stickiness when reset_stickiness_on_commit is False."""
    config = RoutingConfig(
        primary_connection_string="postgresql://primary:5432/db",
        read_replicas=["postgresql://replica:5432/db"],
        reset_stickiness_on_commit=False,
    )

    selectors: dict[str, EngineSelector[Engine]] = {config.read_group: mock_replica_selector}
    session = RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=config,
    )

    insert_stmt = MagicMock(spec=Insert)
    insert_stmt._execution_options = {}
    session.get_bind(clause=insert_stmt)

    session.commit()

    assert stick_to_primary_var.get() is True

    select_stmt = select(1)
    engine = session.get_bind(clause=select_stmt)
    assert engine is mock_primary_engine


def test_rollback_resets_stickiness(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """Test that rollback resets sticky-to-primary state."""
    insert_stmt = MagicMock(spec=Insert)
    insert_stmt._execution_options = {}
    routing_session.get_bind(clause=insert_stmt)

    assert stick_to_primary_var.get() is True

    routing_session.rollback()

    assert stick_to_primary_var.get() is False

    select_stmt = select(1)
    engine = routing_session.get_bind(clause=select_stmt)
    assert engine in mock_replica_engines


def test_sticky_disabled_writes_dont_set_flag(
    mock_primary_engine: Engine,
    mock_replica_selector: RoundRobinSelector[Engine],
    mock_replica_engines: list[Engine],
) -> None:
    """Test that writes don't set stickiness when sticky_after_write is False."""
    config = RoutingConfig(
        primary_connection_string="postgresql://primary:5432/db",
        read_replicas=["postgresql://replica:5432/db"],
        sticky_after_write=False,
    )

    selectors: dict[str, EngineSelector[Engine]] = {config.read_group: mock_replica_selector}
    session = RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=config,
    )

    insert_stmt = MagicMock(spec=Insert)
    insert_stmt._execution_options = {}
    session.get_bind(clause=insert_stmt)

    assert stick_to_primary_var.get() is False

    select_stmt = select(1)
    engine = session.get_bind(clause=select_stmt)
    assert engine in mock_replica_engines


def test_get_bind_with_none_clause_uses_replica(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """Test that get_bind with None clause uses replica."""
    engine = routing_session.get_bind(clause=None)

    assert engine in mock_replica_engines


def test_get_bind_with_none_clause_and_no_replicas(
    mock_primary_engine: Engine,
) -> None:
    """Test that get_bind with None clause falls back to primary when no replicas."""
    config = RoutingConfig(
        primary_connection_string="postgresql://primary:5432/db",
        read_replicas=[],
    )

    selector: RoundRobinSelector[Engine] = RoundRobinSelector([])

    selectors: dict[str, EngineSelector[Engine]] = {config.read_group: selector}

    session = RoutingSyncSession(
        default_engine=mock_primary_engine,
        selectors=selectors,
        routing_config=config,
    )

    engine = session.get_bind(clause=None)

    assert engine is mock_primary_engine


def test_has_for_update_detects_for_update_clause() -> None:
    """Test that _has_for_update correctly detects FOR UPDATE."""
    config = RoutingConfig(primary_connection_string="postgresql://primary:5432/db")
    primary_engine: Engine = MagicMock()
    selector: RoundRobinSelector[Engine] = RoundRobinSelector([])

    selectors: dict[str, EngineSelector[Engine]] = {config.read_group: selector}
    session = RoutingSyncSession(
        default_engine=primary_engine,
        selectors=selectors,
        routing_config=config,
    )

    select_with_for_update = select(1).with_for_update()

    assert session._has_for_update(select_with_for_update) is True

    regular_select = select(1)
    assert session._has_for_update(regular_select) is False

    assert session._has_for_update(None) is False


class RoutingBindUser(UUIDAuditBase):
    """Minimal model for routing bind regression tests."""

    __tablename__ = "routing_bind_sync_users"

    name: Mapped[str] = mapped_column(String(length=100))  # pyright: ignore[reportUninitializedInstanceVariable]


class RoutingBindUserSyncRepository(SQLAlchemySyncRepository[RoutingBindUser]):
    """Sync repository for ``RoutingBindUser``."""

    model_type = RoutingBindUser


@pytest.fixture()
def sqlite_sync_routing_session() -> Iterator[RoutingSyncSession]:
    """Create a sync routing session backed by in-memory SQLite engines."""
    maker = RoutingSyncSessionMaker(
        RoutingConfig(
            primary_connection_string="sqlite://",
            read_replicas=["sqlite://"],
        )
    )
    session = maker()
    try:
        yield session
    finally:
        session.close()
        maker.close_all()


def test_sync_routing_session_exposes_none_bind(sqlite_sync_routing_session: RoutingSyncSession) -> None:
    """A sync routing session must expose ``bind`` as ``None``."""
    assert sqlite_sync_routing_session.bind is None


def test_sync_repository_constructs_with_routing_session(sqlite_sync_routing_session: RoutingSyncSession) -> None:
    """Constructing a sync repository on a routing session must resolve dialect via ``get_bind()``."""
    repo = RoutingBindUserSyncRepository(session=sqlite_sync_routing_session)

    assert repo.session is sqlite_sync_routing_session
    assert repo._dialect.name == "sqlite"
    assert repo._dialect is sqlite_sync_routing_session.get_bind().dialect


def test_get_bind_respects_statement_execution_options_bind_group(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
    mock_replica_engines: list[Engine],
) -> None:
    """Statement execution_options(bind_group=...) routes directly to the target group."""
    stmt_read = select(1).execution_options(bind_group="read")
    assert routing_session.get_bind(clause=stmt_read) in mock_replica_engines

    stmt_default = select(1).execution_options(bind_group="default")
    assert routing_session.get_bind(clause=stmt_default) is mock_primary_engine


class _BrokenExecutionOptionsClause:
    """Stub clause whose get_execution_options raises."""

    def __init__(self, exc_type: type[Exception]) -> None:
        self._exc_type = exc_type
        self._execution_options = {"bind_group": "default"}

    def get_execution_options(self) -> dict[str, str]:
        raise self._exc_type("broken")


class _NonMappingExecutionOptionsClause:
    """Stub clause returning non-Mapping execution options."""

    _execution_options = None

    def get_execution_options(self) -> None:
        return None


@pytest.mark.parametrize("exc_type", [TypeError, AttributeError])
def test_get_bind_execution_options_callable_raises_falls_back_to_private_attr(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
    exc_type: type[Exception],
) -> None:
    """When get_execution_options() raises TypeError or AttributeError, _execution_options is used."""
    assert routing_session.get_bind(clause=_BrokenExecutionOptionsClause(exc_type)) is mock_primary_engine


def test_get_bind_execution_options_non_mapping_falls_back_to_routing(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """When neither get_execution_options() nor _execution_options yields a Mapping, normal routing runs."""
    assert routing_session.get_bind(clause=_NonMappingExecutionOptionsClause()) in mock_replica_engines


def test_get_bind_routes_merge_statement_to_primary_and_sets_sticky(
    routing_session: RoutingSyncSession,
    mock_primary_engine: Engine,
) -> None:
    """MergeStatement routes to the default writer engine and activates sticky primary."""
    table = Table("merge_route_items", MetaData(), Column("id", Integer, primary_key=True))
    stmt = MergeStatement(table=table, source="SELECT 1 AS id", on_condition=text("1 = 1"))

    engine = routing_session.get_bind(clause=stmt)

    assert engine is mock_primary_engine
    assert stick_to_primary_var.get() is True


def test_get_bind_ignores_truthy_mock_is_dml_attribute(
    routing_session: RoutingSyncSession,
    mock_replica_engines: list[Engine],
) -> None:
    """A plain MagicMock clause whose is_dml attribute is a truthy mock is not routed as DML."""
    clause = MagicMock()
    clause._execution_options = {}
    clause._for_update_arg = None

    engine = routing_session.get_bind(clause=clause)

    assert engine in mock_replica_engines
    assert stick_to_primary_var.get() is False


def test_repository_writes_respect_bind_group() -> None:
    """Repository add, add_many, upsert, update_many, and fallback upsert_many route writes to bind_group."""
    from unittest.mock import patch

    from sqlalchemy import create_engine, func
    from sqlalchemy.orm import DeclarativeBase, Session
    from sqlalchemy.pool import StaticPool

    from advanced_alchemy.operations import UpsertStrategy

    class _Base(DeclarativeBase):
        pass

    class _Item(_Base):
        __tablename__ = "routing_bind_group_items"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(length=100))

    class _ItemRepo(SQLAlchemySyncRepository[_Item]):
        model_type = _Item

    default_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    writer_b_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    read_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for eng in (default_engine, writer_b_engine, read_engine):
        _Base.metadata.create_all(eng)

    config = RoutingConfig(
        default_group="default",
        read_group="read",
        engines={"default": ["sqlite://"], "writer_b": ["sqlite://"], "read": ["sqlite://"]},
        reset_stickiness_on_commit=True,
    )
    session = RoutingSyncSession(
        default_engine=default_engine,
        selectors={
            "default": RoundRobinSelector([default_engine]),
            "writer_b": RoundRobinSelector([writer_b_engine]),
            "read": RoundRobinSelector([read_engine]),
        },
        routing_config=config,
    )
    try:
        repo = _ItemRepo(session=session)
        repo.add(_Item(id=1, name="one"), auto_commit=True, bind_group="writer_b")
        repo.add_many([_Item(id=2, name="two"), _Item(id=3, name="three")], auto_commit=True, bind_group="writer_b")
        repo.upsert(_Item(id=1, name="one-updated"), match_fields=["id"], auto_commit=True, bind_group="writer_b")
        with patch.object(repo._dialect, "update_executemany_returning", False):
            repo.update_many([_Item(id=2, name="two-updated")], auto_commit=True, bind_group="writer_b")
        fallback_strategy = UpsertStrategy(
            kind="fallback", dialect_name="sqlite", conflict_columns=("id",), supports_returning=False
        )
        with patch("advanced_alchemy.repository._sync.resolve_upsert_strategy", return_value=fallback_strategy):
            repo.upsert_many(
                [_Item(id=3, name="three-updated"), _Item(id=4, name="four")],
                match_fields=["id"],
                auto_commit=True,
                bind_group="writer_b",
            )

        with Session(writer_b_engine) as verify_b:
            rows = dict(verify_b.execute(select(_Item.id, _Item.name)).all())  # type: ignore[arg-type]
        assert rows == {1: "one-updated", 2: "two-updated", 3: "three-updated", 4: "four"}

        for empty_engine in (default_engine, read_engine):
            with Session(empty_engine) as verify_empty:
                assert verify_empty.scalar(select(func.count()).select_from(_Item)) == 0
    finally:
        session.close()
        _Base.registry.dispose()
        for eng in (default_engine, writer_b_engine, read_engine):
            eng.dispose()

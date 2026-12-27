"""Unit tests for routing sessions.

Tests the session classes that implement read/write routing via get_bind().
"""

import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import closing
from inspect import isawaitable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import (
    Column,
    Delete,
    Engine,
    Insert,
    Integer,
    MetaData,
    String,
    Table,
    Update,
    create_engine,
    func,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

from advanced_alchemy.base import UUIDAuditBase
from advanced_alchemy.config.routing import RoutingConfig
from advanced_alchemy.exceptions import RepositoryError
from advanced_alchemy.operations import MergeStatement, UpsertStrategy
from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemySyncRepository
from advanced_alchemy.routing import RoutingAsyncSessionMaker, RoutingSyncSessionMaker
from advanced_alchemy.routing.context import (
    force_primary_var,
    reset_routing_context,
    stick_to_primary_var,
    use_bind_group,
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
            rows = {item.id: item.name for item in verify_b.scalars(select(_Item)).all()}
        assert rows == {1: "one-updated", 2: "two-updated", 3: "three-updated", 4: "four"}

        for empty_engine in (default_engine, read_engine):
            with Session(empty_engine) as verify_empty:
                assert verify_empty.scalar(select(func.count()).select_from(_Item)) == 0
    finally:
        session.close()
        _Base.registry.dispose()
        for eng in (default_engine, writer_b_engine, read_engine):
            eng.dispose()


class _WriterBase(DeclarativeBase):
    pass


class _WriterItem(_WriterBase):
    __tablename__ = "writer_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


class _SyncWriter(SQLAlchemySyncRepository[_WriterItem]):
    model_type = _WriterItem


class _AsyncWriter(SQLAlchemyAsyncRepository[_WriterItem]):
    model_type = _WriterItem


async def _resolve(result: Any) -> Any:
    return await result if isawaitable(result) else result


@pytest.fixture(params=[False, True], ids=["sync", "async"])
async def writer_repo(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Any]:
    driver = "sqlite+aiosqlite" if request.param else "sqlite"
    engines: dict[str, list[Any]] = {
        group: [f"{driver}:///{tmp_path / group}"] for group in ("default", "writer_b", "read")
    }
    config = RoutingConfig(engines=engines)
    maker = RoutingAsyncSessionMaker(config) if request.param else RoutingSyncSessionMaker(config)
    session = maker()
    try:
        for group in engines:
            with closing(sqlite3.connect(tmp_path / group)) as db:
                db.execute("CREATE TABLE writer_item (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        if isinstance(session, AsyncSession):
            yield _AsyncWriter(session=session)
        else:
            yield _SyncWriter(session=session)
    finally:
        await _resolve(session.close())
        await _resolve(maker.close_all())


def _writer_rows(tmp_path: Path, group: str) -> list[tuple[int, str]]:
    with closing(sqlite3.connect(tmp_path / group)) as db:
        return db.execute("SELECT id, name FROM writer_item ORDER BY id").fetchall()


@pytest.mark.parametrize("auto_commit", [False, True])
@pytest.mark.parametrize("pending", ["new", "dirty", "deleted"])
@pytest.mark.parametrize("operation", ["add", "add_many", "upsert", "update", "update_many", "upsert_many", "fallback"])
async def test_writer_switch_preserves_pending_work(
    writer_repo: Any, tmp_path: Path, auto_commit: bool, pending: str, operation: str
) -> None:
    session = writer_repo.session
    original = _WriterItem(id=1, name="original")
    session.add(original)
    if pending != "new":
        await _resolve(session.flush())
        if pending == "dirty":
            original.name = "changed"
        else:
            await _resolve(session.delete(original))
    candidate = _WriterItem(id=2, name="candidate")
    method = "upsert_many" if operation == "fallback" else operation
    data = [candidate] if method.endswith("_many") else candidate
    options = {"no_merge": True} if operation == "fallback" else {}
    with pytest.raises(RepositoryError, match="writer group"):
        await _resolve(getattr(writer_repo, method)(data, auto_commit=auto_commit, bind_group="writer_b", **options))
    assert session.in_transaction()
    assert list(getattr(session, pending)) == [original]
    assert candidate not in session
    await _resolve(session.commit())
    expected = {"new": [(1, "original")], "dirty": [(1, "changed")], "deleted": []}
    assert _writer_rows(tmp_path, "default") == expected[pending]
    assert _writer_rows(tmp_path, "writer_b") == []


async def test_direct_add_keeps_ambient_writer(writer_repo: Any, tmp_path: Path) -> None:
    with use_bind_group("writer_b"):
        writer_repo.session.add(_WriterItem(id=1, name="first"))
    with pytest.raises(RepositoryError, match="writer group"):
        await _resolve(writer_repo.add(_WriterItem(id=2, name="wrong")))
    await _resolve(writer_repo.add(_WriterItem(id=2, name="second"), bind_group="writer_b", auto_commit=True))
    assert _writer_rows(tmp_path, "writer_b") == [(1, "first"), (2, "second")]
    assert _writer_rows(tmp_path, "default") == []


@pytest.mark.parametrize("auto_commit", [False, True])
async def test_pending_changes_stay_on_the_original_writer(writer_repo: Any, tmp_path: Path, auto_commit: bool) -> None:
    original = await _resolve(
        writer_repo.add(
            _WriterItem(id=1, name="original"), bind_group="writer_b", auto_commit=auto_commit, auto_refresh=True
        )
    )
    assert original.name == "original"
    original.name = "changed"
    with pytest.raises(RepositoryError, match="writer group"):
        await _resolve(writer_repo.add(_WriterItem(id=2, name="default")))
    added = await _resolve(
        writer_repo.add(_WriterItem(id=2, name="second"), bind_group="writer_b", auto_commit=True, auto_refresh=True)
    )
    assert added.name == "second"
    await _resolve(
        writer_repo.add_many([_WriterItem(id=3, name="third")], bind_group="writer_b", auto_commit=auto_commit)
    )
    updated = await _resolve(
        writer_repo.upsert(
            _WriterItem(id=3, name="updated"), bind_group="writer_b", auto_commit=auto_commit, auto_refresh=True
        )
    )
    assert updated.name == "updated"
    await _resolve(
        writer_repo.update_many([_WriterItem(id=2, name="updated")], bind_group="writer_b", auto_commit=auto_commit)
    )
    await _resolve(
        writer_repo.upsert_many(
            [_WriterItem(id=4, name="fourth")], bind_group="writer_b", no_merge=True, auto_commit=auto_commit
        )
    )
    await _resolve(writer_repo.session.commit())
    assert _writer_rows(tmp_path, "writer_b") == [(1, "changed"), (2, "updated"), (3, "updated"), (4, "fourth")]
    assert _writer_rows(tmp_path, "default") == _writer_rows(tmp_path, "read") == []


def _make_three_group_routing_sync(tmp_path: Path) -> tuple[RoutingSyncSessionMaker, dict[str, Path]]:
    paths = {group: tmp_path / f"{group}.db" for group in ("default", "writer_b", "read")}
    for path in paths.values():
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE writer_item (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    config = RoutingConfig(engines={group: [f"sqlite:///{path}"] for group, path in paths.items()})
    return RoutingSyncSessionMaker(config), paths


def test_query_repository_bind_group_sync_and_context_preservation(tmp_path: Path) -> None:
    """QueryRepository routes all methods via bind_group; commit/rollback preserve caller routing contexts."""
    from advanced_alchemy.repository import SQLAlchemySyncQueryRepository
    from advanced_alchemy.routing import primary_context
    from advanced_alchemy.routing.context import bind_group_var

    reset_routing_context()
    maker, paths = _make_three_group_routing_sync(tmp_path)
    with closing(sqlite3.connect(paths["default"])) as db:
        db.execute("INSERT INTO writer_item (id, name) VALUES (1, 'from-default')")
        db.commit()
    with closing(sqlite3.connect(paths["writer_b"])) as db:
        db.execute("INSERT INTO writer_item (id, name) VALUES (1, 'from-writer-b'), (2, 'second-b')")
        db.commit()
    with closing(sqlite3.connect(paths["read"])) as db:
        db.execute("INSERT INTO writer_item (id, name) VALUES (1, 'from-read')")
        db.commit()

    session = maker()
    try:
        qrepo = SQLAlchemySyncQueryRepository(session=session)
        assert qrepo.count(select(_WriterItem), bind_group="writer_b") == 2
        assert qrepo.count(select(_WriterItem), bind_group="read") == 1
        assert (
            qrepo.get_one(select(_WriterItem).where(_WriterItem.id == 1), bind_group="writer_b").name == "from-writer-b"
        )
        assert qrepo.get_one_or_none(select(_WriterItem).where(_WriterItem.id == 2), bind_group="read") is None
        rows = qrepo.get_many(select(_WriterItem), bind_group="writer_b")
        assert len(rows) == 2
        items_win, total_win = qrepo.get_many_and_count(
            select(_WriterItem).limit(1).offset(10), count_with_window_function=True, bind_group="writer_b"
        )
        assert items_win == []
        assert total_win == 2
        items_basic, total_basic = qrepo.get_many_and_count(
            select(_WriterItem), count_with_window_function=False, bind_group="writer_b"
        )
        assert len(items_basic) == 2
        assert total_basic == 2

        # commit() and rollback() preserve caller use_bind_group() and primary_context() while resetting stickiness
        with use_bind_group("writer_b"), primary_context():
            stick_to_primary_var.set(True)
            session.commit()
            assert bind_group_var.get() == "writer_b"
            assert force_primary_var.get() is True
            assert stick_to_primary_var.get() is False

            stick_to_primary_var.set(True)
            session.rollback()
            assert bind_group_var.get() == "writer_b"
            assert force_primary_var.get() is True
            assert stick_to_primary_var.get() is False
    finally:
        session.close()
        maker.close_all()
        reset_routing_context()


def test_routing_listeners_active_without_importing_repository(tmp_path: Path) -> None:
    """Importing RoutingSyncSession alone (under lazy imports) must register and enforce isolation listeners."""
    import subprocess
    import sys

    db_a = tmp_path / "iso_a.db"
    db_b = tmp_path / "iso_b.db"
    code = f"""
import sys
from sqlalchemy import Integer, String, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Mapper, mapped_column
from advanced_alchemy.config.routing import RoutingConfig
from advanced_alchemy.exceptions import RepositoryError
from advanced_alchemy.routing import RoutingSyncSessionMaker, use_bind_group
from advanced_alchemy.routing.session import (
    RoutingSyncSession,
    _remember_attached_writer,
    _remember_loaded_writer,
    _remember_refreshed_writer,
    _validate_routing_before_flush,
)

assert "advanced_alchemy.repository" not in sys.modules
assert event.contains(RoutingSyncSession, "after_attach", _remember_attached_writer)
assert event.contains(RoutingSyncSession, "before_flush", _validate_routing_before_flush)
assert not event.contains(Mapper, "load", _remember_loaded_writer)
assert not event.contains(Mapper, "refresh", _remember_refreshed_writer)

class Base(DeclarativeBase):
    pass

class Item(Base):
    __tablename__ = "iso_item"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(20))

eng_a = create_engine("sqlite:///{db_a}")
eng_b = create_engine("sqlite:///{db_b}")
Base.metadata.create_all(eng_a)
Base.metadata.create_all(eng_b)
eng_a.dispose()
eng_b.dispose()
cfg = RoutingConfig(engines={{"default": ["sqlite:///{db_a}"], "b": ["sqlite:///{db_b}"]}})
maker = RoutingSyncSessionMaker(cfg)
session = maker()
assert event.contains(Mapper, "load", _remember_loaded_writer)
assert event.contains(Mapper, "refresh", _remember_refreshed_writer)
try:
    with use_bind_group("b"):
        session.add(Item(id=1, name="x"))
    try:
        session.flush()
    except RepositoryError:
        pass
    else:
        raise AssertionError("Expected RepositoryError on cross-group flush without importing repository")
finally:
    session.close()
    maker.close_all()
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_routing_rollback_evicts_transient_and_autoflush_direct_flush_isolated(tmp_path: Path) -> None:
    """rollback() prunes transient tracking, autoflush/direct flush enforce writer isolation, and default clears stale entries."""
    from advanced_alchemy.routing.session import _ROUTING_INSTANCE_GROUPS_KEY, record_routing_instance_group

    reset_routing_context()
    maker, _paths = _make_three_group_routing_sync(tmp_path)
    session = maker()
    try:
        # 1. Transient added under writer_b is pruned on rollback()
        transient = _WriterItem(id=1, name="transient")
        with use_bind_group("writer_b"):
            session.add(transient)
        assert len(session.info.get(_ROUTING_INSTANCE_GROUPS_KEY, {})) == 1
        session.rollback()
        assert len(session.info.get(_ROUTING_INSTANCE_GROUPS_KEY, {})) == 0

        # 2. Direct session.flush() on default rejects pending writer_b work
        item_b = _WriterItem(id=2, name="on-b")
        with use_bind_group("writer_b"):
            session.add(item_b)
        with pytest.raises(RepositoryError, match="writer group"):
            session.flush()

        # 3. Autoflush triggered by read on a different bind_group rejects cross-group flush
        repo = _SyncWriter(session=session)
        with pytest.raises(RepositoryError, match="writer group"):
            repo.get_many(bind_group="default")

        # Flushing in original writer_b succeeds
        with use_bind_group("writer_b"):
            session.commit()

        # 4. Recording default group clears stale non-default entry
        assert len(session.info.get(_ROUTING_INSTANCE_GROUPS_KEY, {})) == 1
        record_routing_instance_group(session, (item_b,), None)
        assert len(session.info.get(_ROUTING_INSTANCE_GROUPS_KEY, {})) == 0
    finally:
        session.close()
        maker.close_all()
        reset_routing_context()


def test_routing_sync_lazy_execute_and_bind_arguments_writer_isolation() -> None:
    """Raw lazy execute(), use_bind_group() lazy iteration, and bind_arguments enforce writer isolation."""

    class _Base(DeclarativeBase):
        pass

    class _Row(_Base):
        __tablename__ = "routing_lazy_iso_rows"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        name: Mapped[str] = mapped_column(String(50))

    default_engine = create_engine("sqlite:///:memory:")
    writer_b_engine = create_engine("sqlite:///:memory:")
    read_engine = create_engine("sqlite:///:memory:")
    for eng in (default_engine, writer_b_engine, read_engine):
        _Base.metadata.create_all(eng)
    with Session(writer_b_engine) as seed:
        seed.add(_Row(id=10, name="from_writer_b"))
        seed.commit()

    config = RoutingConfig(
        default_group="default",
        read_group="read",
        engines={"default": ["sqlite:///:memory:"], "writer_b": ["sqlite:///:memory:"], "read": ["sqlite:///:memory:"]},
    )
    selectors: dict[str, EngineSelector[Any]] = {
        "default": RoundRobinSelector([default_engine]),
        "writer_b": RoundRobinSelector([writer_b_engine]),
        "read": RoundRobinSelector([read_engine]),
    }

    try:
        # 1. Raw lazy execute(execution_options={"bind_group": "writer_b"}) + iteration after execute() returns
        with RoutingSyncSession(routing_config=config, selectors=selectors, default_engine=default_engine) as session:
            result = session.execute(select(_Row), execution_options={"bind_group": "writer_b"})
            row = result.scalar_one()
            assert row.name == "from_writer_b"
            row.name = "mutated_lazy"
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.flush()
            with use_bind_group("writer_b"):
                session.commit()
            session.rollback()

        # 2. Lazy result from use_bind_group("writer_b") iterated after leaving context still tracks writer_b
        with RoutingSyncSession(routing_config=config, selectors=selectors, default_engine=default_engine) as session:
            with use_bind_group("writer_b"):
                result = session.execute(select(_Row))
            row = result.scalar_one()
            assert row.name == "mutated_lazy"
            row.name = "mutated_outside"
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.flush()
            session.rollback()

        # 3. bind_arguments={"bind_group": "writer_b"} without execution_options triggers before_flush isolation
        with RoutingSyncSession(routing_config=config, selectors=selectors, default_engine=default_engine) as session:
            session.add(_Row(id=1, name="pending_default"))
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.execute(select(_Row), bind_arguments={"bind_group": "writer_b"})
            session.rollback()

        # 4. bind_arguments takes precedence over execution_options (matching get_bind())
        with RoutingSyncSession(routing_config=config, selectors=selectors, default_engine=default_engine) as session:
            with use_bind_group("writer_b"):
                session.add(_Row(id=2, name="pending_writer_b"))
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.execute(
                    select(_Row),
                    execution_options={"bind_group": "writer_b"},
                    bind_arguments={"bind_group": "default"},
                )
            session.rollback()
    finally:
        default_engine.dispose()
        writer_b_engine.dispose()
        read_engine.dispose()


def test_routing_populate_existing_and_refresh_update_tracked_writer_group() -> None:
    """populate_existing=True refreshes and session.refresh() update tracked writer groups for loaded instances."""

    class _Base(DeclarativeBase):
        pass

    class _Row(_Base):
        __tablename__ = "routing_refresh_iso_rows"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        name: Mapped[str] = mapped_column(String(50))

    default_engine = create_engine("sqlite:///:memory:")
    writer_b_engine = create_engine("sqlite:///:memory:")
    read_engine = create_engine("sqlite:///:memory:")
    for eng in (default_engine, writer_b_engine, read_engine):
        _Base.metadata.create_all(eng)
    with Session(default_engine) as seed_def:
        seed_def.add(_Row(id=1, name="from_default"))
        seed_def.commit()
    with Session(writer_b_engine) as seed_b:
        seed_b.add(_Row(id=1, name="from_writer_b"))
        seed_b.commit()

    config = RoutingConfig(
        default_group="default",
        read_group="read",
        engines={"default": ["sqlite:///:memory:"], "writer_b": ["sqlite:///:memory:"], "read": ["sqlite:///:memory:"]},
    )
    selectors: dict[str, EngineSelector[Any]] = {
        "default": RoundRobinSelector([default_engine]),
        "writer_b": RoundRobinSelector([writer_b_engine]),
        "read": RoundRobinSelector([read_engine]),
    }

    try:
        with RoutingSyncSession(routing_config=config, selectors=selectors, default_engine=default_engine) as session:
            # 1. Load from default, then refresh same identity via populate_existing=True from writer_b (lazy iteration)
            row = session.execute(select(_Row), execution_options={"bind_group": "default"}).scalar_one()
            assert row.name == "from_default"

            lazy_result = session.execute(
                select(_Row).execution_options(populate_existing=True),
                execution_options={"bind_group": "writer_b"},
            )
            refreshed = lazy_result.scalar_one()
            assert refreshed is row
            assert refreshed.name == "from_writer_b"

            refreshed.name = "updated_on_writer_b"
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.flush()
            with use_bind_group("writer_b"):
                session.commit()

            # 2. Refresh same identity via populate_existing=True from default clears stale writer_b tracking
            refreshed_default = session.execute(
                select(_Row).execution_options(populate_existing=True),
                execution_options={"bind_group": "default"},
            ).scalar_one()
            assert refreshed_default is row
            assert refreshed_default.name == "from_default"

            refreshed_default.name = "updated_on_default"
            with pytest.raises(RepositoryError, match="Cannot switch writer group"), use_bind_group("writer_b"):
                session.flush()
            session.commit()

            # 3. Explicit session.refresh() under use_bind_group("writer_b") also updates tracked writer group
            with use_bind_group("writer_b"):
                session.refresh(row)
            assert row.name == "updated_on_writer_b"
            row.name = "second_writer_b_update"
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.flush()
            with use_bind_group("writer_b"):
                session.commit()

        with Session(default_engine) as verify_def:
            assert verify_def.get(_Row, 1).name == "updated_on_default"  # type: ignore[union-attr]
        with Session(writer_b_engine) as verify_b:
            assert verify_b.get(_Row, 1).name == "second_writer_b_update"  # type: ignore[union-attr]
    finally:
        default_engine.dispose()
        writer_b_engine.dispose()
        read_engine.dispose()
        reset_routing_context()


def test_routing_partial_refresh_and_deferred_load_preserve_tracked_writer_group() -> None:
    """Deferred column loads, partial session.refresh(), and expired-attr reads do not clobber writer tracking."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import DeclarativeBase, Session, deferred

    reset_routing_context()

    class _Base(DeclarativeBase):
        pass

    class _Doc(_Base):
        __tablename__ = "routing_partial_refresh_doc"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        name: Mapped[str] = mapped_column(String(50))
        bio: Mapped[str] = deferred(mapped_column(String(100)))

    default_engine = create_engine("sqlite:///:memory:")
    writer_b_engine = create_engine("sqlite:///:memory:")
    read_engine = create_engine("sqlite:///:memory:")
    for eng, label in ((default_engine, "default"), (writer_b_engine, "writer_b"), (read_engine, "read")):
        _Base.metadata.create_all(eng)
        with Session(eng) as seed:
            seed.add(_Doc(id=1, name=f"name_{label}", bio=f"bio_{label}"))
            seed.commit()

    config = RoutingConfig(
        default_group="default",
        read_group="read",
        sticky_after_write=False,
        engines={"default": ["sqlite:///:memory:"], "writer_b": ["sqlite:///:memory:"], "read": ["sqlite:///:memory:"]},
    )
    selectors: dict[str, EngineSelector[Any]] = {
        "default": RoundRobinSelector([default_engine]),
        "writer_b": RoundRobinSelector([writer_b_engine]),
        "read": RoundRobinSelector([read_engine]),
    }

    try:
        # 1. Deferred column load on a dirty writer_b instance (outside use_bind_group) preserves writer_b tracking
        with RoutingSyncSession(
            routing_config=config, selectors=selectors, default_engine=default_engine, autoflush=False
        ) as session:
            with use_bind_group("writer_b"):
                doc = session.execute(select(_Doc).where(_Doc.id == 1)).scalar_one()
            doc.name = "mutated_on_writer_b"
            _ = doc.bio
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.commit()
            with use_bind_group("writer_b"):
                session.commit()

        # 2. Partial session.refresh(doc, ["bio"]) on a dirty writer_b instance preserves writer_b tracking
        with RoutingSyncSession(
            routing_config=config, selectors=selectors, default_engine=default_engine, autoflush=False
        ) as session:
            with use_bind_group("writer_b"):
                doc2 = session.execute(select(_Doc).where(_Doc.id == 1)).scalar_one()
            doc2.name = "mutated_again_on_writer_b"
            session.refresh(doc2, ["bio"])
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.commit()
            with use_bind_group("writer_b"):
                session.commit()

        # 3. Expired-attribute lazy reload after commit(expire_on_commit=True) preserves writer_b tracking
        with RoutingSyncSession(
            routing_config=config, selectors=selectors, default_engine=default_engine, expire_on_commit=True
        ) as session:
            with use_bind_group("writer_b"):
                doc3 = session.execute(select(_Doc).where(_Doc.id == 1)).scalar_one()
                doc3.name = "committed_on_writer_b"
                session.commit()
            _ = doc3.name
            doc3.name = "post_expire_writer_b_edit"
            with pytest.raises(RepositoryError, match="Cannot switch writer group"):
                session.commit()
            with use_bind_group("writer_b"):
                session.commit()

        with Session(default_engine) as verify_def:
            assert verify_def.get(_Doc, 1).name == "name_default"  # type: ignore[union-attr]
        with Session(writer_b_engine) as verify_b:
            assert verify_b.get(_Doc, 1).name == "post_expire_writer_b_edit"  # type: ignore[union-attr]
    finally:
        default_engine.dispose()
        writer_b_engine.dispose()
        read_engine.dispose()
        reset_routing_context()

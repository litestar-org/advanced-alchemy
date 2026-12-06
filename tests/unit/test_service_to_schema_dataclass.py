"""to_schema conversion into standard-library and Pydantic dataclasses."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Optional

import pytest
from pydantic import field_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass
from sqlalchemy import create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from advanced_alchemy.exceptions import AdvancedAlchemyError
from advanced_alchemy.filters import CursorFilter, LimitOffsetFilter
from advanced_alchemy.service import CursorPagination, OffsetPagination, ResultConverter


class DataclassBase(DeclarativeBase):
    pass


class Book(DataclassBase):
    __tablename__ = "to_schema_dataclass_book"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    pages: Mapped[int]


@dataclass(frozen=True)
class BookRead:
    id: int
    title: str
    label: str = field(default="book", init=False)


@dataclass
class BookSummary:
    title: str
    edition: Optional[int] = None


VALIDATED: list[str] = []


@pydantic_dataclass
class BookValidated:
    id: int
    title: str

    @field_validator("title")
    @classmethod
    def shout(cls, value: str) -> str:
        VALIDATED.append(value)
        return value.upper()


class NotASchema:
    pass


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    DataclassBase.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(Book(id=i, title=f"book {i}", pages=i * 100) for i in range(1, 6))
        db.commit()
        yield db
    engine.dispose()


@pytest.fixture(params=[True, False], ids=["msgspec", "no-msgspec"])
def msgspec_installed(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    monkeypatch.setattr("advanced_alchemy.service._util.MSGSPEC_INSTALLED", request.param)
    return bool(request.param)


def books(session: Session) -> list[Book]:
    return list(session.scalars(select(Book).order_by(Book.id)))


@pytest.mark.usefixtures("msgspec_installed")
def test_single_item(session: Session) -> None:
    book = books(session)[0]

    converted = ResultConverter().to_schema(book, schema_type=BookRead)

    assert converted == BookRead(id=1, title="book 1")
    assert converted.label == "book"


@pytest.mark.usefixtures("msgspec_installed")
def test_offset_page(session: Session) -> None:
    rows = books(session)[1:3]

    page = ResultConverter().to_schema(rows, 5, filters=[LimitOffsetFilter(limit=2, offset=1)], schema_type=BookRead)

    assert isinstance(page, OffsetPagination)
    assert page.items == [BookRead(id=2, title="book 2"), BookRead(id=3, title="book 3")]
    assert (page.limit, page.offset, page.total) == (2, 1, 5)


@pytest.mark.usefixtures("msgspec_installed")
def test_cursor_page(session: Session) -> None:
    cursor_filter = CursorFilter([("id", "asc")], 2)
    rows = list(session.scalars(cursor_filter.append_to_statement(select(Book), Book)))

    page = ResultConverter().to_schema(rows, filters=[cursor_filter], schema_type=BookRead, pagination_type="cursor")

    assert isinstance(page, CursorPagination)
    assert page.items == [BookRead(id=1, title="book 1"), BookRead(id=2, title="book 2")]
    assert page.has_next is True


@pytest.mark.usefixtures("msgspec_installed")
def test_rows_mappings_and_dicts(session: Session) -> None:
    rows: list[Any] = list(session.execute(select(Book.id, Book.title).where(Book.id == 4)).all())
    mapping = session.execute(select(Book.id, Book.title).where(Book.id == 5)).mappings().one()
    converter = ResultConverter()

    assert converter.to_schema(rows, schema_type=BookRead).items == [BookRead(id=4, title="book 4")]
    assert converter.to_schema(mapping, schema_type=BookRead) == BookRead(id=5, title="book 5")
    assert converter.to_schema({"id": 6, "title": "book 6", "pages": 600}, schema_type=BookRead) == BookRead(
        id=6, title="book 6"
    )


@pytest.mark.usefixtures("msgspec_installed")
def test_missing_optional_field_uses_default(session: Session) -> None:
    book = books(session)[0]

    assert ResultConverter().to_schema(book, schema_type=BookSummary) == BookSummary(title="book 1")


def test_expired_attributes_load_without_msgspec(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("advanced_alchemy.service._util.MSGSPEC_INSTALLED", False)
    book = books(session)[0]
    session.expire(book)

    assert ResultConverter().to_schema(book, schema_type=BookRead) == BookRead(id=1, title="book 1")


@pytest.mark.usefixtures("msgspec_installed")
def test_pydantic_dataclass_runs_validators(session: Session) -> None:
    rows = books(session)[:2]
    converter = ResultConverter()
    VALIDATED.clear()

    single = converter.to_schema(rows[0], schema_type=BookValidated)
    page = converter.to_schema(rows, schema_type=BookValidated)

    assert single == BookValidated(id=1, title="BOOK 1")
    assert page.items == [BookValidated(id=1, title="BOOK 1"), BookValidated(id=2, title="BOOK 2")]
    assert VALIDATED[:3] == ["book 1", "book 1", "book 2"]


def test_unsupported_schema_type_is_rejected(session: Session) -> None:
    book = books(session)[0]
    schema_type: Any = NotASchema

    with pytest.raises(AdvancedAlchemyError, match="dataclass"):
        ResultConverter().to_schema(book, schema_type=schema_type)


def test_pydantic_dataclass_to_schema_nested_orm_from_attributes() -> None:
    """Pydantic dataclass to_schema validates nested ORM objects via from_attributes=True."""
    from pydantic import BaseModel
    from pydantic.dataclasses import dataclass as pydantic_dataclass

    class NestedChild(BaseModel):
        label: str

    @pydantic_dataclass
    class ParentSchema:
        id: int
        child: NestedChild

    class _OrmChild:
        def __init__(self, label: str) -> None:
            self.label = label

    class _OrmParent:
        def __init__(self, id_: int, child: _OrmChild) -> None:
            self.id = id_
            self.child = child

    converter = ResultConverter()
    parent_one: Any = _OrmParent(1, _OrmChild("a"))
    parent_list: Any = [_OrmParent(1, _OrmChild("a")), _OrmParent(2, _OrmChild("b"))]
    single = converter.to_schema(parent_one, schema_type=ParentSchema)
    assert single == ParentSchema(id=1, child=NestedChild(label="a"))

    page = converter.to_schema(parent_list, schema_type=ParentSchema)
    assert page.items == [
        ParentSchema(id=1, child=NestedChild(label="a")),
        ParentSchema(id=2, child=NestedChild(label="b")),
    ]


def test_service_model_type_binding_explicit_and_subclass(session: Session) -> None:
    """Explicit model_type= and subclass model re-binding are honored on repository services."""
    from typing import cast

    from sqlalchemy import Integer, String
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

    from advanced_alchemy.service import SQLAlchemySyncRepositoryService

    class _Base(DeclarativeBase):
        pass

    class _ModelA(_Base):
        __tablename__ = "svc_model_a"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    class _ModelB(_Base):
        __tablename__ = "svc_model_b"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(50))

    class _BaseService(SQLAlchemySyncRepositoryService[_ModelA]):
        pass

    class _SubService(_BaseService, SQLAlchemySyncRepositoryService[_ModelB]):  # type: ignore[misc]
        pass

    assert cast("Any", _SubService).repository_type.model_type is _ModelB

    svc_override = cast("Any", _BaseService)(session=session, model_type=_ModelB)
    assert svc_override.repository.model_type is _ModelB

import datetime as dt
from typing import Annotated, Any, Callable, Optional
from uuid import UUID

from litestar import Litestar
from litestar import di as litestar_di
from litestar.controller import Controller
from litestar.di import NamedDependency
from litestar.handlers.http_handlers.decorators import delete, get, patch, post
from litestar.params import JSONBody, PathParameter, QueryParameter
from pydantic import BaseModel as _BaseModel
from pydantic import TypeAdapter
from sqlalchemy import ForeignKey
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from advanced_alchemy.base import UUIDAuditBase, UUIDBase
from advanced_alchemy.config import AsyncSessionConfig
from advanced_alchemy.extensions.litestar.plugins import SQLAlchemyAsyncConfig, SQLAlchemyPlugin
from advanced_alchemy.filters import LimitOffsetFilter
from advanced_alchemy.repository import SQLAlchemyAsyncRepository
from advanced_alchemy.service import OffsetPagination

_Provider: Optional[type[Any]] = getattr(litestar_di, "Provider", None)


def _dependency(fn: Callable[..., Any], *, key: str, sync_to_thread: Optional[bool] = None) -> Any:
    """Build a Litestar 3 ``Provider`` or Litestar 2 ``Provide``."""
    if _Provider is not None:
        return _Provider(fn, key=key, sync_to_thread=sync_to_thread)
    if sync_to_thread is None:
        return litestar_di.Provide(fn)
    return litestar_di.Provide(fn, sync_to_thread=sync_to_thread)


class BaseModel(_BaseModel):
    """Extend Pydantic's BaseModel to enable ORM mode"""

    model_config = {"from_attributes": True}


class AuthorModel(UUIDBase):
    __tablename__ = "author"
    name: Mapped[str]
    dob: Mapped[Optional[dt.date]]
    books: Mapped[list["BookModel"]] = relationship(back_populates="author", lazy="noload")


class BookModel(UUIDAuditBase):
    __tablename__ = "book"
    title: Mapped[str]
    author_id: Mapped[UUID] = mapped_column(ForeignKey("author.id"))
    author: Mapped[AuthorModel] = relationship(lazy="joined", innerjoin=True, viewonly=True)


class Author(BaseModel):
    id: Optional[UUID] = None
    name: str
    dob: Optional[dt.date] = None


class AuthorCreate(BaseModel):
    name: str
    dob: Optional[dt.date] = None


class AuthorUpdate(BaseModel):
    name: Optional[str] = None
    dob: Optional[dt.date] = None


class AuthorRepository(SQLAlchemyAsyncRepository[AuthorModel]):
    """Author repository."""

    model_type = AuthorModel


async def provide_authors_repo(db_session: NamedDependency[AsyncSession]) -> AuthorRepository:
    """This provides the default Authors repository."""
    return AuthorRepository(session=db_session)


async def provide_author_details_repo(db_session: NamedDependency[AsyncSession]) -> AuthorRepository:
    """This provides a simple example demonstrating how to override the join options for the repository."""
    return AuthorRepository(load=[AuthorModel.books], session=db_session)


def provide_limit_offset_pagination(
    current_page: Annotated[int, QueryParameter(ge=1, name="currentPage")] = 1,
    page_size: Annotated[int, QueryParameter(name="pageSize", ge=1)] = 10,
) -> LimitOffsetFilter:
    """Add offset/limit pagination.

    Return type consumed by `Repository.apply_limit_offset_pagination()`.

    Parameters
    ----------
    current_page : int
        LIMIT to apply to select.
    page_size : int
        OFFSET to apply to select.
    """
    return LimitOffsetFilter(page_size, page_size * (current_page - 1))


class AuthorController(Controller):
    """Author CRUD"""

    dependencies = {"authors_repo": _dependency(provide_authors_repo, key="authors_repo")}

    @get(path="/authors")
    async def list_authors(
        self,
        authors_repo: NamedDependency[AuthorRepository],
        limit_offset: NamedDependency[LimitOffsetFilter],
    ) -> OffsetPagination[Author]:
        """List authors."""
        results, total = await authors_repo.get_many_and_count(limit_offset)
        type_adapter = TypeAdapter(list[Author])
        return OffsetPagination[Author](
            items=type_adapter.validate_python(results),
            total=total,
            limit=limit_offset.limit,
            offset=limit_offset.offset,
        )

    @post(path="/authors")
    async def create_author(
        self,
        authors_repo: NamedDependency[AuthorRepository],
        data: JSONBody[AuthorCreate],
    ) -> Author:
        """Create a new author."""
        obj = await authors_repo.add(
            AuthorModel(**data.model_dump(exclude_unset=True, exclude_none=True)),
        )
        await authors_repo.session.commit()
        return Author.model_validate(obj)

    @get(
        path="/authors/{author_id:uuid}",
        dependencies={"authors_repo": _dependency(provide_author_details_repo, key="authors_repo")},
    )
    async def get_author(
        self,
        authors_repo: NamedDependency[AuthorRepository],
        author_id: Annotated[
            UUID,
            PathParameter(
                title="Author ID",
                description="The author to retrieve.",
            ),
        ],
    ) -> Author:
        """Get an existing author."""
        obj = await authors_repo.get(author_id)
        return Author.model_validate(obj)

    @patch(
        path="/authors/{author_id:uuid}",
        dependencies={"authors_repo": _dependency(provide_author_details_repo, key="authors_repo")},
    )
    async def update_author(
        self,
        authors_repo: NamedDependency[AuthorRepository],
        data: JSONBody[AuthorUpdate],
        author_id: Annotated[
            UUID,
            PathParameter(
                title="Author ID",
                description="The author to update.",
            ),
        ],
    ) -> Author:
        """Update an author."""
        raw_obj = data.model_dump(exclude_unset=True, exclude_none=True)
        raw_obj.update({"id": author_id})
        obj = await authors_repo.update(AuthorModel(**raw_obj))
        await authors_repo.session.commit()
        return Author.model_validate(obj)

    @delete(path="/authors/{author_id:uuid}")
    async def delete_author(
        self,
        authors_repo: NamedDependency[AuthorRepository],
        author_id: Annotated[
            UUID,
            PathParameter(
                title="Author ID",
                description="The author to delete.",
            ),
        ],
    ) -> None:
        """Delete a author from the system."""
        _ = await authors_repo.delete(author_id)
        await authors_repo.session.commit()


session_config = AsyncSessionConfig(expire_on_commit=False)
alchemy_config = SQLAlchemyAsyncConfig(
    connection_string="sqlite+aiosqlite:///test.sqlite",
    session_config=session_config,
    create_all=True,
)


app = Litestar(
    route_handlers=[AuthorController],
    plugins=[SQLAlchemyPlugin(config=alchemy_config)],
    dependencies={
        "limit_offset": _dependency(
            provide_limit_offset_pagination,
            key="limit_offset",
            sync_to_thread=False,
        )
    },
)

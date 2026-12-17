"""Regression test for GitHub issue #790.

``service.update()`` with an existing ``item_id`` copies the attributes
produced by ``to_model_on_update()`` onto the fetched, session-attached
instance. A common pattern for handling many-to-many relationships in that
hook is to build a transient model and assign already-persistent related
rows onto one of its relationships, e.g.::

    async def to_model_on_update(self, data):
        data = schema_dump(data)
        role_ids = data.pop("roles", None)
        model = await self.to_model(data)
        if role_ids is not None:
            model.roles = await RoleRepository(
                session=self.repository.session
            ).get_many(
                InCollectionFilter(
                    field_name="id", values=role_ids
                )
            )
        return model

Because ``back_populates`` synchronization is a Python-side event that fires
regardless of session state, that assignment also appends the transient
``model`` into each related ``Role.users`` collection - even though ``model``
is discarded immediately after and never added to the session. The next
autoflush then tries to write that pairing, fails because the transient side
has no identity, and emits::

    SAWarning: Object of type <User> not in session, add operation along
    'Role.users' won't proceed

The secondary-table rows still end up correct (the real, session-attached
instance is what ultimately gets assigned), so the warning is spurious - but
it makes callers suspect the update silently failed.
"""

from __future__ import annotations

import warnings
from typing import Any, Optional
from uuid import UUID

import pytest
from sqlalchemy import Column, ForeignKey, String, Table
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, attribute_keyed_dict, mapped_column, relationship, selectinload

from advanced_alchemy import base, mixins
from advanced_alchemy.filters import InCollectionFilter
from advanced_alchemy.repository import SQLAlchemyAsyncRepository
from advanced_alchemy.service import SQLAlchemyAsyncRepositoryService
from advanced_alchemy.utils.serialization import schema_dump

pytestmark = [pytest.mark.integration, pytest.mark.aiosqlite, pytest.mark.xdist_group("sqlite")]

_service_registry = base.create_registry()


class UUIDBase(mixins.UUIDPrimaryKey, base.CommonTableAttributes, DeclarativeBase):
    registry = _service_registry


user_role_790 = Table(
    "user_role_790",
    UUIDBase.metadata,
    Column("user_id", ForeignKey("user_790.id"), primary_key=True),
    Column("role_id", ForeignKey("role_790.id"), primary_key=True),
)


class User790(UUIDBase):
    __tablename__ = "user_790"

    alias: Mapped[str] = mapped_column(String(50))
    roles: Mapped[list[Role790]] = relationship(secondary=user_role_790, back_populates="users", lazy="raise")


class Role790(UUIDBase):
    __tablename__ = "role_790"

    name: Mapped[str] = mapped_column(String(50))
    users: Mapped[list[User790]] = relationship(secondary=user_role_790, back_populates="roles", lazy="raise")


class RoleRepository790(SQLAlchemyAsyncRepository[Role790]):
    model_type = Role790


class UserRepository790(SQLAlchemyAsyncRepository[User790]):
    model_type = User790


class UserService790(SQLAlchemyAsyncRepositoryService[User790]):
    repository_type = UserRepository790

    async def to_model_on_update(self, data: Any) -> Any:
        data = schema_dump(data)
        role_ids = data.pop("roles", None)
        model = await self.to_model(data)
        if role_ids is not None:
            model.roles = await RoleRepository790(session=self.repository.session).get_many(
                InCollectionFilter(field_name="id", values=role_ids)
            )
        return model


@pytest.fixture
async def user_790_session() -> Any:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(UUIDBase.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def test_service_update_m2m_relationship_no_sawarning_github_790(user_790_session: AsyncSession) -> None:
    """``service.update()`` must not emit a spurious SAWarning when
    ``to_model_on_update`` resolves many-to-many ids into related objects,
    and the association rows must be persisted correctly (GitHub #790)."""
    session = user_790_session
    role1 = Role790(name="admin")
    role2 = Role790(name="editor")
    user = User790(alias="orig")
    session.add_all([role1, role2, user])
    await session.commit()
    user_id: UUID = user.id
    role_ids = [role1.id, role2.id]

    service = UserService790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"roles": role_ids, "alias": "x"},
            user_id,
            load=[selectinload(User790.roles)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.alias == "x"

    async with AsyncSession(session.bind, expire_on_commit=False) as check_session:
        check = await check_session.get(User790, user_id)
        assert check is not None
        await check_session.refresh(check, attribute_names=["roles"])
        assert sorted(r.name for r in check.roles) == ["admin", "editor"]


async def test_service_update_m2m_relationship_clear_no_sawarning_github_790(
    user_790_session: AsyncSession,
) -> None:
    """Boundary case: clearing a many-to-many relationship to an empty list
    through the same hook must also be warning-free and persist correctly."""
    session = user_790_session
    role1 = Role790(name="admin")
    user = User790(alias="orig")
    session.add_all([role1, user])
    await session.commit()
    await session.execute(user_role_790.insert().values(user_id=user.id, role_id=role1.id))
    await session.commit()
    user_id: UUID = user.id

    service = UserService790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"roles": [], "alias": "cleared"},
            user_id,
            load=[selectinload(User790.roles)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.alias == "cleared"

    async with AsyncSession(session.bind, expire_on_commit=False) as check_session:
        check = await check_session.get(User790, user_id)
        assert check is not None
        await check_session.refresh(check, attribute_names=["roles"])
        assert list(check.roles) == []


team_member_790 = Table(
    "team_member_790",
    UUIDBase.metadata,
    Column("team_id", ForeignKey("team_790.id"), primary_key=True),
    Column("member_id", ForeignKey("member_790.id"), primary_key=True),
)


class Team790(UUIDBase):
    __tablename__ = "team_790"

    label: Mapped[str] = mapped_column(String(50))
    members: Mapped[dict[str, Member790]] = relationship(
        secondary=team_member_790,
        collection_class=attribute_keyed_dict("name"),
        back_populates="teams",
        lazy="raise",
    )


class Member790(UUIDBase):
    __tablename__ = "member_790"

    name: Mapped[str] = mapped_column(String(50))
    teams: Mapped[list[Team790]] = relationship(secondary=team_member_790, back_populates="members", lazy="raise")


class MemberRepository790(SQLAlchemyAsyncRepository[Member790]):
    model_type = Member790


class TeamRepository790(SQLAlchemyAsyncRepository[Team790]):
    model_type = Team790


class TeamService790(SQLAlchemyAsyncRepositoryService[Team790]):
    repository_type = TeamRepository790

    async def to_model_on_update(self, data: Any) -> Any:
        data = schema_dump(data)
        member_ids = data.pop("members", None)
        model = await self.to_model(data)
        if member_ids is not None:
            members = await MemberRepository790(session=self.repository.session).get_many(
                InCollectionFilter(field_name="id", values=member_ids)
            )
            model.members = {member.name: member for member in members}
        return model


async def test_service_update_m2m_dict_collection_no_sawarning_github_790(user_790_session: AsyncSession) -> None:
    """A dict-keyed collection (``attribute_keyed_dict``) assigned by the hook is a
    mapping of related objects, not one related object; it must be detached per
    value and must not raise."""
    session = user_790_session
    alice = Member790(name="alice")
    bob = Member790(name="bob")
    team = Team790(label="orig")
    session.add_all([alice, bob, team])
    await session.commit()
    team_id: UUID = team.id

    service = TeamService790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"members": [alice.id, bob.id], "label": "renamed"},
            team_id,
            load=[selectinload(Team790.members)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.label == "renamed"

    async with AsyncSession(session.bind, expire_on_commit=False) as check_session:
        check = await check_session.get(Team790, team_id)
        assert check is not None
        await check_session.refresh(check, attribute_names=["members"])
        assert sorted(check.members) == ["alice", "bob"]


tag_post_790 = Table(
    "tag_post_790",
    UUIDBase.metadata,
    Column("tag_id", ForeignKey("tag_790.id"), primary_key=True),
    Column("post_id", ForeignKey("post_790.id"), primary_key=True),
)


class Post790(UUIDBase):
    __tablename__ = "post_790"

    title: Mapped[str] = mapped_column(String(50))
    tags: Mapped[list[Tag790]] = relationship(secondary=tag_post_790, back_populates="posts", lazy="raise")


class Tag790(UUIDBase):
    """Tag model whose ``posts`` collection is materialized rather than ``lazy="raise"``."""

    __tablename__ = "tag_790"

    name: Mapped[str] = mapped_column(String(50))
    posts: Mapped[list[Post790]] = relationship(secondary=tag_post_790, back_populates="tags")


class TagRepository790(SQLAlchemyAsyncRepository[Tag790]):
    model_type = Tag790


class PostRepository790(SQLAlchemyAsyncRepository[Post790]):
    model_type = Post790


class PostService790(SQLAlchemyAsyncRepositoryService[Post790]):
    repository_type = PostRepository790

    async def to_model_on_update(self, data: Any) -> Any:
        data = schema_dump(data)
        tag_ids = data.pop("tags", None)
        model = await self.to_model(data)
        if tag_ids is not None:
            model.tags = await TagRepository790(session=self.repository.session).get_many(
                InCollectionFilter(field_name="id", values=tag_ids)
            )
        return model


async def test_service_update_m2m_relationship_materialized_backref_no_sawarning_github_790(
    user_790_session: AsyncSession,
) -> None:
    """When the back-populated collection is already loaded (a plain list in
    ``__dict__``, not a ``lazy="raise"`` pending mutation), the helper must
    remove the transient instance from that materialized list instead."""
    session = user_790_session
    tag1 = Tag790(name="release")
    post = Post790(title="orig")
    session.add_all([tag1, post])
    await session.commit()
    post_id: UUID = post.id
    tag_ids = [tag1.id]

    await session.refresh(tag1, attribute_names=["posts"])
    assert tag1.__dict__["posts"] == []

    service = PostService790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"tags": tag_ids, "title": "renamed"},
            post_id,
            load=[selectinload(Post790.tags)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.title == "renamed"
    assert [p.id for p in tag1.__dict__["posts"]] == [post_id]

    async with AsyncSession(session.bind, expire_on_commit=False) as check_session:
        check = await check_session.get(Post790, post_id)
        assert check is not None
        await check_session.refresh(check, attribute_names=["tags"])
        assert [t.name for t in check.tags] == ["release"]


label_note_790 = Table(
    "label_note_790",
    UUIDBase.metadata,
    Column("label_id", ForeignKey("label_790.id"), primary_key=True),
    Column("note_id", ForeignKey("note_790.id"), primary_key=True),
)


class Note790(UUIDBase):
    __tablename__ = "note_790"

    title: Mapped[str] = mapped_column(String(50))
    labels: Mapped[list[Label790]] = relationship(secondary=label_note_790, back_populates="notes", lazy="raise")


class Label790(UUIDBase):
    """Label model whose back-populated ``notes`` collection is a loaded dict keyed by ``title``."""

    __tablename__ = "label_790"

    name: Mapped[str] = mapped_column(String(50))
    notes: Mapped[dict[str, Note790]] = relationship(
        secondary=label_note_790, back_populates="labels", collection_class=attribute_keyed_dict("title")
    )


class LabelRepository790(SQLAlchemyAsyncRepository[Label790]):
    model_type = Label790


class NoteRepository790(SQLAlchemyAsyncRepository[Note790]):
    model_type = Note790


class NoteService790(SQLAlchemyAsyncRepositoryService[Note790]):
    repository_type = NoteRepository790

    async def to_model_on_update(self, data: Any) -> Any:
        data = schema_dump(data)
        label_ids = data.pop("labels", None)
        model = await self.to_model(data)
        if label_ids is not None:
            model.labels = await LabelRepository790(session=self.repository.session).get_many(
                InCollectionFilter(field_name="id", values=label_ids)
            )
        return model


async def test_service_update_m2m_relationship_materialized_dict_backref_no_sawarning_github_790(
    user_790_session: AsyncSession,
) -> None:
    """When the back-populated collection is already loaded as a dict
    (``attribute_keyed_dict``), the helper must remove the transient instance
    from that dict by value and leave only the persistent instances in it,
    including one that was there before the update."""
    session = user_790_session
    label1 = Label790(name="release")
    label2 = Label790(name="docs")
    note = Note790(title="orig")
    other = Note790(title="other")
    label1.notes["other"] = other
    session.add_all([label1, label2, note, other])
    await session.commit()
    note_id: UUID = note.id
    label_ids = [label1.id, label2.id]

    await session.refresh(label1, attribute_names=["notes"])
    await session.refresh(label2, attribute_names=["notes"])
    assert label1.__dict__["notes"] == {"other": other}
    assert label2.__dict__["notes"] == {}

    service = NoteService790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"labels": label_ids, "title": "renamed"},
            note_id,
            load=[selectinload(Note790.labels)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.title == "renamed"
    assert updated is note
    assert label1.__dict__["notes"] == {"other": other, "renamed": note}
    assert label2.__dict__["notes"] == {"renamed": note}

    async with AsyncSession(session.bind, expire_on_commit=False) as check_session:
        check = await check_session.get(Note790, note_id)
        assert check is not None
        await check_session.refresh(check, attribute_names=["labels"])
        assert sorted(label.name for label in check.labels) == ["docs", "release"]


class UserServiceTransientRelated790(SQLAlchemyAsyncRepositoryService[User790]):
    """Variant of :class:`UserService790` whose hook also assigns a brand-new,
    never-persisted ``Role790`` alongside the resolved ones - the detach
    helper must skip it rather than crash on a related object with no session."""

    repository_type = UserRepository790

    async def to_model_on_update(self, data: Any) -> Any:
        data = schema_dump(data)
        role_ids = data.pop("roles", None)
        model = await self.to_model(data)
        if role_ids is not None:
            roles = await RoleRepository790(session=self.repository.session).get_many(
                InCollectionFilter(field_name="id", values=role_ids)
            )
            model.roles = [*roles, Role790(name="not_yet_persisted")]
        return model


async def test_service_update_m2m_relationship_skips_transient_related_github_790(
    user_790_session: AsyncSession,
) -> None:
    """A related object with no session (still transient) among the resolved
    values must be skipped by the detach helper, not treated as a pollution
    source to clean up."""
    session = user_790_session
    role1 = Role790(name="admin")
    user = User790(alias="orig")
    session.add_all([role1, user])
    await session.commit()
    user_id: UUID = user.id
    role_ids = [role1.id]

    service = UserServiceTransientRelated790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"roles": role_ids, "alias": "x"},
            user_id,
            load=[selectinload(User790.roles)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.alias == "x"


class Wallet790(UUIDBase):
    __tablename__ = "wallet_790"

    balance: Mapped[int] = mapped_column(default=0)
    owner_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("owner_790.id"), unique=True)
    owner: Mapped[Optional[Owner790]] = relationship(back_populates="wallet")


class Owner790(UUIDBase):
    """Owner model with a scalar one-to-one ``wallet`` relationship."""

    __tablename__ = "owner_790"

    name: Mapped[str] = mapped_column(String(50))
    wallet: Mapped[Optional[Wallet790]] = relationship(back_populates="owner", uselist=False)


class WalletRepository790(SQLAlchemyAsyncRepository[Wallet790]):
    model_type = Wallet790


class OwnerRepository790(SQLAlchemyAsyncRepository[Owner790]):
    model_type = Owner790


class OwnerService790(SQLAlchemyAsyncRepositoryService[Owner790]):
    repository_type = OwnerRepository790

    async def to_model_on_update(self, data: Any) -> Any:
        data = schema_dump(data)
        wallet_id = data.pop("wallet_id", None)
        model = await self.to_model(data)
        if wallet_id is not None:
            model.wallet = await WalletRepository790(session=self.repository.session).get_one(id=wallet_id)
        return model


async def test_service_update_scalar_relationship_no_sawarning_github_790(
    user_790_session: AsyncSession,
) -> None:
    """A scalar (one-to-one) relationship resolved by the hook must also be
    detached from its persistent related object's scalar backref, not just
    from list/dict-shaped collections."""
    session = user_790_session
    wallet = Wallet790(balance=100, owner_id=None)
    owner = Owner790(name="orig")
    session.add_all([wallet, owner])
    await session.commit()
    owner_id: UUID = owner.id
    wallet_id: UUID = wallet.id

    service = OwnerService790(session=session)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        updated = await service.update(
            {"wallet_id": wallet_id, "name": "renamed"},
            owner_id,
            load=[selectinload(Owner790.wallet)],
            auto_commit=True,
        )

    assert not _sa_warnings(caught), [str(w.message) for w in _sa_warnings(caught)]
    assert updated.name == "renamed"
    assert wallet.__dict__.get("owner") is not None
    assert wallet.__dict__["owner"].id == owner_id

    async with AsyncSession(session.bind, expire_on_commit=False) as check_session:
        check = await check_session.get(Owner790, owner_id)
        assert check is not None
        await check_session.refresh(check, attribute_names=["wallet"])
        assert check.wallet is not None
        assert check.wallet.id == wallet_id


def _sa_warnings(caught: list[warnings.WarningMessage]) -> list[warnings.WarningMessage]:
    return [w for w in caught if "not in session" in str(w.message)]

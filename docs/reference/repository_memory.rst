===================
Memory Repositories
===================

.. py:module:: advanced_alchemy.repository.memory

Mock repositories evaluate basic column predicates against loaded model values.
Boolean and null literals in comparisons retain SQL filtering semantics, including
``is_(True)``, ``is_not(False)``, and ``is_(None)``. SQL function expressions require
a database-backed repository.

Typing Services with Mock Repositories
--------------------------------------

To substitute a mock repository for a database-backed repository in tests without
violating static type checks, parameterize your service against
:class:`~advanced_alchemy.repository.SQLAlchemyAsyncRepositoryProtocol` (or
:class:`~advanced_alchemy.repository.SQLAlchemySyncRepositoryProtocol`, or a custom
sub-protocol extending either):

.. code-block:: python

    from typing import Optional, Protocol

    from sqlalchemy.orm import Mapped

    from advanced_alchemy.base import BigIntBase
    from advanced_alchemy.repository import SQLAlchemyAsyncRepository, SQLAlchemyAsyncRepositoryProtocol
    from advanced_alchemy.repository.memory import SQLAlchemyAsyncMockRepository
    from advanced_alchemy.service import SQLAlchemyAsyncRepositoryService


    class User(BigIntBase):
        __tablename__ = "user"
        email: Mapped[str]


    class UserRepositoryProtocol(SQLAlchemyAsyncRepositoryProtocol[User], Protocol):
        async def get_by_email(self, email: str) -> Optional[User]: ...


    class UserRepository(SQLAlchemyAsyncRepository[User]):
        model_type = User

        async def get_by_email(self, email: str) -> Optional[User]:
            return await self.get_one_or_none(email=email)


    class FakeUserRepository(SQLAlchemyAsyncMockRepository[User]):
        model_type = User

        async def get_by_email(self, email: str) -> Optional[User]:
            return await self.get_one_or_none(email=email)


    class UserService(SQLAlchemyAsyncRepositoryService[User, UserRepositoryProtocol]):
        repository_type: type[UserRepositoryProtocol] = UserRepository


    class FakeUserService(UserService):
        repository_type = FakeUserRepository

You can also pass ``repository_type=FakeUserRepository`` directly to
``UserService(session=session, repository_type=FakeUserRepository)`` or
``UserService.new(session=session, repository_type=FakeUserRepository)``.

Async Memory Repositories
-------------------------

.. autoclass:: advanced_alchemy.repository.memory.SQLAlchemyAsyncMockRepository
    :members: add, add_many, count, delete, delete_many, delete_where, exists, get, get_and_update, get_one, get_one_or_none, get_or_upsert, list, list_and_count, update, update_many, upsert, upsert_many, check_health
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.repository.memory.SQLAlchemyAsyncMockSlugRepository
    :members: get_by_slug, get_available_slug
    :no-inherited-members:
    :show-inheritance:

Sync Memory Repositories
------------------------

.. autoclass:: advanced_alchemy.repository.memory.SQLAlchemySyncMockRepository
    :members: check_health
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.repository.memory.SQLAlchemySyncMockSlugRepository
    :members: get_by_slug, get_available_slug
    :no-inherited-members:
    :show-inheritance:

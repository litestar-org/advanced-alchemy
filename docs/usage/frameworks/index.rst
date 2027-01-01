======================
Framework Integrations
======================

Advanced Alchemy provides first-party web framework integrations that manage engine startup and disposal, configure per-request session lifecycles, and re-export core models, repositories, services, and filters.

At a Glance
-----------

.. list-table::
   :header-rows: 1
   :widths: 16 24 42 18

   * - Framework
     - Setup Class
     - Included Features
     - CLI Tool
   * - :doc:`Litestar <litestar>`
     - ``SQLAlchemyPlugin``
     - Automatic DI, :doc:`DTOs & filters <litestar_dtos>`, :doc:`session stores <litestar_sessions>`, and :doc:`file uploads <litestar_storage>`
     - ``litestar database``
   * - :doc:`FastAPI <fastapi>`
     - ``AdvancedAlchemy``
     - Lifespan sessions, :doc:`Depends services & filters <fastapi_dependencies>`, and :doc:`file uploads <fastapi_storage>`
     - ``alchemy``
   * - :doc:`Starlette <starlette>`
     - ``AdvancedAlchemy``
     - ASGI session middleware, lazy ``request.state`` sessions, and multi-database support
     - ``alchemy``
   * - :doc:`Flask <flask>`
     - ``AdvancedAlchemy``
     - App-context sessions, sync/async bridge, and ``jsonify()`` service helper
     - ``flask database``
   * - :doc:`Sanic <sanic>`
     - ``AdvancedAlchemy``
     - ``sanic-ext`` dependency injection, per-request ``request.ctx`` sessions, and multi-binds
     - ``alchemy``

Choose Your Framework
---------------------

.. grid:: 1 1 2 2
    :padding: 0
    :gutter: 3

    .. grid-item-card:: :octicon:`zap` Litestar
      :link: litestar
      :link-type: doc

      Full plugin integration with DTOs, controller dependency injection, server-side session stores, file storage, and ``litestar database`` commands.

    .. grid-item-card:: :octicon:`rocket` FastAPI
      :link: fastapi
      :link-type: doc

      ASGI lifespan management, typed ``Depends`` providers for services and OpenAPI query filters, multi-binds, and multipart file storage.

    .. grid-item-card:: :octicon:`globe` Starlette
      :link: starlette
      :link-type: doc

      ASGI middleware that creates lazy per-request sync or async sessions on ``request.state`` across single or multiple databases.

    .. grid-item-card:: :octicon:`server` Flask
      :link: flask
      :link-type: doc

      App-context WSGI and async route sessions, ``FlaskServiceMixin`` JSON responses, and built-in ``flask database`` migration commands.

    .. grid-item-card:: :octicon:`flame` Sanic
      :link: sanic
      :link-type: doc

      Automatic session injection with ``sanic-ext``, per-request ``request.ctx`` sessions, and multi-database bind keys.

    .. grid-item-card:: :octicon:`book` Extensions API Reference
      :link: /reference/extensions/index
      :link-type: doc

      Full class, provider, DTO, store, and CLI signatures for all five framework packages.

Using an External Dependency Injection Container
------------------------------------------------

You can wire Advanced Alchemy into any external dependency injection container
without depending on framework-specific session hooks. Bind the database
configuration and engine at application scope, yield a session per request, and
construct services or :class:`~advanced_alchemy.service.ServiceGroup` instances
inside request scope:

.. code-block:: python

    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
    from sqlalchemy.orm import Mapped

    from advanced_alchemy.base import UUIDBase
    from advanced_alchemy.config import SQLAlchemyAsyncConfig
    from advanced_alchemy.repository import SQLAlchemyAsyncRepository
    from advanced_alchemy.service import SQLAlchemyAsyncRepositoryService


    class ItemModel(UUIDBase):
        __tablename__ = "external_di_item"
        name: Mapped[str]


    class ItemService(SQLAlchemyAsyncRepositoryService[ItemModel]):
        class Repo(SQLAlchemyAsyncRepository[ItemModel]):
            model_type = ItemModel

        repository_type = Repo


    async def provide_engine(config: SQLAlchemyAsyncConfig) -> AsyncIterator[AsyncEngine]:
        engine = config.get_engine()
        try:
            yield engine
        finally:
            await engine.dispose()


    async def provide_session(config: SQLAlchemyAsyncConfig) -> AsyncIterator[AsyncSession]:
        async with config.get_session() as session:
            yield session


    async def provide_item_service(session: AsyncSession) -> AsyncIterator[ItemService]:
        async with ItemService.new(session=session) as service:
            yield service

Keep query filter and pagination providers (such as
:func:`~advanced_alchemy.extensions.litestar.providers.create_filter_dependencies`
or :func:`~advanced_alchemy.extensions.fastapi.providers.provide_filters`) on
the web framework's native route dependency layer so OpenAPI query parameter
inspection continues to work alongside your container's injected services.

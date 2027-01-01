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

Every framework configuration (Litestar, FastAPI, Starlette, Sanic, and Flask)
accepts two keyword-only options (on Python 3.10+) for integrating with an
external dependency injection container without opening duplicate connection
pools or running conflicting session hooks:

- ``disable_di=True`` skips registering the framework's built-in dependency
  providers, ``before_send`` hooks, and request session middleware while
  keeping CLI commands, serialization/DTO plugins, ``signature_namespace``, and
  exception handlers active.
- ``manage_lifespan`` controls engine startup, ``create_all``, and shutdown
  disposal. It defaults to ``not disable_di``.

Choose one ownership model and share a single configuration instance so only
one SQLAlchemy engine and connection pool exists for the application:

- **External container owns both engine and sessions** (``disable_di=True``):
  the plugin skips its lifespan handler, and your container calls
  ``config.get_engine()`` on startup, ``engine.dispose()`` on shutdown, and
  ``config.get_session()`` per request.
- **Plugin owns the engine pool, external container owns sessions**
  (``disable_di=True, manage_lifespan=True``): the framework lifespan starts
  and disposes the single engine pool, and your container yields sessions from
  ``config.get_session()`` without disposing the engine itself.

.. code-block:: python

    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
    from sqlalchemy.orm import Mapped

    from advanced_alchemy.base import UUIDBase
    from advanced_alchemy.extensions.litestar import SQLAlchemyAsyncConfig, SQLAlchemyPlugin
    from advanced_alchemy.repository import SQLAlchemyAsyncRepository
    from advanced_alchemy.service import SQLAlchemyAsyncRepositoryService


    class ItemModel(UUIDBase):
        __tablename__ = "external_di_item"
        name: Mapped[str]


    class ItemService(SQLAlchemyAsyncRepositoryService[ItemModel]):
        class Repo(SQLAlchemyAsyncRepository[ItemModel]):
            model_type = ItemModel

        repository_type = Repo


    db_config = SQLAlchemyAsyncConfig(
        connection_string="sqlite+aiosqlite:///:memory:",
        disable_di=True,
    )
    plugin = SQLAlchemyPlugin(config=db_config)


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

.. note::
    Do not create separate ``SQLAlchemyAsyncConfig`` instances for the
    framework plugin and your external container, and do not call
    ``engine.dispose()`` in your container when ``manage_lifespan=True``.

Keep query filter and pagination providers (such as
:func:`~advanced_alchemy.extensions.litestar.providers.create_filter_dependencies`
or :func:`~advanced_alchemy.extensions.fastapi.providers.provide_filters`) on
the web framework's native route dependency layer so OpenAPI query parameter
inspection continues to work alongside your container's injected services.

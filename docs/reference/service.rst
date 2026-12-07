========
Services
========

.. py:module:: advanced_alchemy.service

Full CRUD services extend :class:`SQLAlchemyAsyncRepositoryReadService` and :class:`SQLAlchemySyncRepositoryReadService`. See also :doc:`service_read`, :doc:`service_conversion`, and :doc:`service_composition`.

Async Repository Service
------------------------

.. autoclass:: advanced_alchemy.service.SQLAlchemyAsyncRepositoryService
    :members: create, create_many, update, update_many, upsert, upsert_many, get_or_upsert, get_and_update, delete, delete_many, delete_where
    :no-inherited-members:
    :show-inheritance:

Sync Repository Service
-----------------------

:class:`SQLAlchemySyncRepositoryService` mirrors the full method surface of :class:`SQLAlchemyAsyncRepositoryService` using synchronous SQLAlchemy sessions.

.. autoclass:: advanced_alchemy.service.SQLAlchemySyncRepositoryService
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. toctree::
    :hidden:

    Read & Query Services <service_read>
    Schema Conversion & Pagination <service_conversion>
    Service Composition <service_composition>

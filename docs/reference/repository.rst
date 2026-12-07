============
Repositories
============

.. py:module:: advanced_alchemy.repository

Core CRUD, bulk upsert, and query repositories. See also :doc:`repository_query`, :doc:`repository_protocols`, and :doc:`repository_memory`.

Async Repository
----------------

.. autoclass:: advanced_alchemy.repository.SQLAlchemyAsyncRepository
    :members: add, add_many, get, get_or_none, get_one, get_one_or_none, get_many, get_many_and_count, count, exists, update, update_many, upsert, upsert_many, get_or_upsert, get_and_update, delete, delete_many, delete_where, check_health
    :no-inherited-members:
    :show-inheritance:

Sync Repository
---------------

:class:`SQLAlchemySyncRepository` mirrors the full method surface of :class:`SQLAlchemyAsyncRepository` using synchronous SQLAlchemy sessions.

.. autoclass:: advanced_alchemy.repository.SQLAlchemySyncRepository
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. toctree::
    :hidden:

    Slug & Query Repositories <repository_query>
    Protocols & Helpers <repository_protocols>
    Memory Repositories <repository_memory>

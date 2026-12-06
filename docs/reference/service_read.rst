=====================
Read & Query Services
=====================

.. py:currentmodule:: advanced_alchemy.service

Read-Only Repository Services
-----------------------------

.. autoclass:: advanced_alchemy.service.SQLAlchemyAsyncRepositoryReadService
    :members: repository_type, repository, new, get, get_or_none, get_one, get_one_or_none, get_many, get_many_and_count, count, exists, to_model, to_model_on_create, to_model_on_update, to_model_on_delete, to_model_on_upsert
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.service.SQLAlchemySyncRepositoryReadService
    :members: repository_type
    :no-inherited-members:
    :show-inheritance:

Raw SQL Query Services
----------------------

.. autoclass:: advanced_alchemy.service.SQLAlchemyAsyncQueryService
    :members: new
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.service.SQLAlchemySyncQueryService
    :no-members:
    :no-inherited-members:
    :show-inheritance:

=========================
Slug & Query Repositories
=========================

.. py:currentmodule:: advanced_alchemy.repository

Slug Repositories
-----------------

.. autoclass:: advanced_alchemy.repository.SQLAlchemyAsyncSlugRepository
    :members: get_by_slug, get_available_slug
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.repository.SQLAlchemySyncSlugRepository
    :no-members:
    :no-inherited-members:
    :show-inheritance:

Raw SQL Query Repositories
--------------------------

.. autoclass:: advanced_alchemy.repository.SQLAlchemyAsyncQueryRepository
    :members: get_one, get_one_or_none, get_many, get_many_and_count, count, check_not_found, execute
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.repository.SQLAlchemySyncQueryRepository
    :no-members:
    :no-inherited-members:
    :show-inheritance:

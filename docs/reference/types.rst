============
Custom Types
============

.. py:module:: advanced_alchemy.types

Dialect-aware SQLAlchemy column types. See also :doc:`types_storage` for object storage types and :doc:`types_security` for encrypted columns, password hashes, one-time codes, and TOTP secrets.

Identifiers, Timestamps & JSON Types
------------------------------------

.. autoclass:: advanced_alchemy.types.GUID
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.DateTimeUTC
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. py:data:: BigIntIdentity
    :type: sqlalchemy.types.TypeEngine

    Dialect-aware 64-bit integer identity column type.

.. py:data:: JsonB
    :type: sqlalchemy.types.TypeEngine

    Dialect-aware JSONB column type with binary JSON support on PostgreSQL and Oracle.

.. autoclass:: advanced_alchemy.types.ORA_JSONB
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.Bool
    :no-members:
    :no-inherited-members:
    :show-inheritance:

Vectors, Collections & Feature Flags
------------------------------------

.. autoclass:: advanced_alchemy.types.Vector
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.MutableList
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. py:data:: UUID_UTILS_INSTALLED
    :type: bool

    Boolean flag indicating whether ``uuid-utils`` is installed.

.. py:data:: NANOID_INSTALLED
    :type: bool

    Boolean flag indicating whether ``fastnanoid`` is installed.

.. toctree::
    :hidden:

    Object Storage <types_storage>
    Encryption & Auth <types_security>

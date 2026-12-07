====================
Object Storage Types
====================

.. py:currentmodule:: advanced_alchemy.types

File Column & Wrapper Types
---------------------------

.. autoclass:: advanced_alchemy.types.StoredObject
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.FileObject
    :members: save, save_async, get_content, get_content_async, delete, delete_async, sign, sign_async
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.FileObjectList
    :no-members:
    :no-inherited-members:
    :show-inheritance:

Storage Backends & Registry
---------------------------

.. autoclass:: advanced_alchemy.types.StorageBackend
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.StorageRegistry
    :members: register_backend, get_backend, set_default_backend, is_registered, unregister_backend, clear_backends
    :no-inherited-members:
    :show-inheritance:

.. py:data:: storages
    :type: StorageRegistry

    Default global :class:`~advanced_alchemy.types.StorageRegistry` singleton.

.. autodata:: advanced_alchemy.types.StorageBackendT
    :no-value:

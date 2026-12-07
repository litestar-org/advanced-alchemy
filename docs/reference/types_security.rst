=========================================
Encryption, Password Hashing & Auth Types
=========================================

.. py:currentmodule:: advanced_alchemy.types

Encrypted Columns & Backends
----------------------------

.. autoclass:: advanced_alchemy.types.EncryptedString
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.EncryptedText
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.EncryptionBackend
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.FernetBackend
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.PGCryptoBackend
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. py:data:: DEFAULT_ENCRYPTION_KEY_ENV
    :type: str

    Default environment variable name (``ADVANCED_ALCHEMY_ENCRYPTION_KEY``) consulted by encrypted column types when no explicit or default key is configured.

.. autofunction:: advanced_alchemy.types.get_default_encryption_key

.. autofunction:: advanced_alchemy.types.set_default_encryption_key

Password Hashing
----------------

.. autoclass:: advanced_alchemy.types.PasswordHash
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.HashedPassword
    :members: verify, verify_and_update
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.password_hash.base.HashingBackend
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.password_hash.argon2.Argon2Hasher
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.password_hash.bcrypt.BcryptHasher
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.password_hash.passlib.PasslibHasher
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.password_hash.pwdlib.PwdlibHasher
    :no-members:
    :no-inherited-members:
    :show-inheritance:

One-Time Codes & TOTP
---------------------

.. autoclass:: advanced_alchemy.types.OneTimeCode
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.HashedOneTimeCode
    :members: verify, redeem, consume, register_failure, is_expired, is_used, is_locked, is_redeemable
    :no-inherited-members:
    :show-inheritance:

.. autofunction:: advanced_alchemy.types.generate_one_time_code

.. autoclass:: advanced_alchemy.types.TOTPSecret
    :no-members:
    :no-inherited-members:
    :show-inheritance:

.. autoclass:: advanced_alchemy.types.TOTPProvider
    :members: secret, now, verify, provisioning_uri
    :no-inherited-members:
    :show-inheritance:

.. autofunction:: advanced_alchemy.types.generate_totp_secret

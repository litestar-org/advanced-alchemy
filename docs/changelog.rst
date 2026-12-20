:orphan:

1.x Changelog
=============

.. changelog:: 1.13.0

    .. note::
        **1.13.0 upgrade notes**

        - ``DateTimeUTC()`` now emits a deprecation warning when ``fsp`` is omitted
          on MySQL/MariaDB (``DATETIME``) and Oracle (``DATE``), where whole-second
          storage truncates fractional seconds. Pass ``DateTimeUTC(fsp=6)`` to
          preserve microseconds or ``DateTimeUTC(fsp=0)`` to keep whole-second
          precision and silence the warning (``fsp=6`` becomes the default in 2.0).
        - :attr:`~advanced_alchemy.extensions.litestar.store.StoreModelMixin.expires_at`
          is now nullable so non-expiring entries store ``NULL`` instead of
          ``datetime.max``; alter existing ``NOT NULL`` columns before storing
          entries without an expiration.
        - Non-integrity SQLAlchemy :class:`~sqlalchemy.exc.StatementError`
          subclasses now raise :class:`~advanced_alchemy.exceptions.RepositoryError`
          instead of :class:`~advanced_alchemy.exceptions.IntegrityError`.
        - ``EncryptedString`` resolves keys lazily from engine config,
          ``set_default_encryption_key()``, ``ADVANCED_ALCHEMY_ENCRYPTION_KEY``,
          or a key derived via HMAC-SHA256 from non-empty ``SECRET_KEY`` when
          ``key_env`` is omitted. Rotating ``SECRET_KEY`` makes rows encrypted
          under that fallback undecryptable. ``TOTPSecret`` does not use the
          ``SECRET_KEY`` fallback and requires an explicit key, configured
          default, or ``ADVANCED_ALCHEMY_ENCRYPTION_KEY``. Explicit empty keys
          raise ``ImproperConfigurationError``.
        - New DuckDB ``Vector`` columns use native ``FLOAT[dim]`` / ``FLOAT[]``
          storage; existing ``JSON`` columns remain readable, though distance
          comparators require migrating those columns to ``FLOAT[dim]``. Alembic
          templates auto-enable ``alembic-postgresql-enum`` when installed.

    .. change:: honor bind_group on repository writes and reject cockroachdb MERGE
        :type: bugfix
        :pr: 961

        Routes ``add``, ``add_many``, ``upsert``, ``update_many``, and fallback
        ``upsert_many`` calls (including post-commit refreshes on ``add`` and
        ``upsert``) through the resolved ``bind_group`` context in sync and async
        repositories. Raises ``NotImplementedError`` up front when
        ``OnConflictUpsert.create_merge_upsert`` or ``create_merge_many`` is
        called with ``dialect_name="cockroachdb"``.

    .. change:: convert nested TypedDict ORM relationships and widen to_schema overloads
        :type: bugfix
        :pr: 960

        Recursively normalizes nested ``TypedDict`` fields (direct, sequence, and
        mapping fields) from ORM relationships in
        :meth:`~advanced_alchemy.service.ResultConverter.to_schema` and widens
        ``to_schema`` static overloads so ``Optional``, ``Annotated``, and
        nullable sequence inputs type-check without casting.

    .. change:: fix MERGE routing, password-hash cache keys, and upsert execution options
        :type: bugfix
        :pr: 947

        Marks :class:`~advanced_alchemy.operations.MergeStatement` with
        ``is_dml = True``, ``inherit_cache = False``, and SQLAlchemy ``Generative``
        support so ``.execution_options(...)`` clones cleanly, and updates
        ``RoutingSyncSession`` to route ``is_dml is True`` clauses to writers.
        Copies ``execution_options`` before defaulting ``populate_existing=True``
        on returning ``update_many`` calls and propagates execution options across
        all ``_execute_upsert_chunk`` branches. Adds ``_static_cache_key``
        properties on ``PasswordHash`` and ``OneTimeCode`` covering built-in
        ``pwdlib`` hashers, bound ``__slots__`` on custom backends, and
        ``cache_ok = True`` subclass attributes (returning ``NO_CACHE`` for custom
        ``pwdlib`` hashers), and removes deprecated ``future=True`` from Alembic
        ``env.py`` templates.

    .. change:: add SECRET_KEY fallback, session config options, and mssql-python extra
        :type: feature
        :pr: 947

        Adds HMAC-SHA256 key derivation from non-empty ``SECRET_KEY`` as a
        fallback on ``EncryptedString`` when ``ADVANCED_ALCHEMY_ENCRYPTION_KEY``
        and ``key_env`` are unset (while keeping ``TOTPSecret`` fail-closed).
        Honors ``AsyncSessionConfig.sync_session_class`` subclasses,
        ``sessionmaker`` instances, and callable factories alongside session
        listeners (raising ``ImproperConfigurationError`` when combined with
        ``routing_config``), adds ``close_resets_only`` to ``GenericSessionConfig``,
        adds the ``mssql-python`` optional extra (Python 3.10+), and refreshes
        ``uv.lock`` SQLAlchemy pins (``2.0.59`` / ``2.1.10``).

    .. change:: defer optional dependency and subpackage imports
        :type: misc
        :pr: 945

        Defers optional dependency imports (``pydantic``, ``msgspec``, ``attrs``,
        ``cattrs``, ``sqlmodel``, ``uuid_utils``, ``litestar``, ``numpy``, and
        ``uvloop``), ``advanced_alchemy.extensions.fastapi`` re-exports, and
        top-level subpackage re-exports via module ``__getattr__`` and a lazy
        SQLAlchemy type-annotation registry so importing ``advanced_alchemy``
        avoids eagerly loading unused optional packages.

    .. change:: cache mapper metadata and streamline repository bulk paths
        :type: misc
        :pr: 944

        Caches mapper reflection metadata across repositories and model mixins,
        reduces redundant per-row work in ``SQLAlchemyAsyncRepository`` and
        ``SQLAlchemySyncRepository`` bulk operations, and trims overhead in cache
        serializers.

    .. change:: add concrete container fast paths across core and extensions
        :type: misc
        :pr: 943

        Adds exact-type fast paths for concrete containers and removes redundant
        lookups across core utilities and framework extensions.

    .. change:: precompile regexes, add ASCII slugify fast path, and reuse CSV buffers
        :type: misc
        :pr: 942

        Precompiles hot-path regular expressions, adds an ASCII fast path to
        ``slugify`` (without caching inputs), exports ``camelize`` with
        ``maxsize=1024``, initializes and reuses CSV writer buffers lazily during
        fixture serialization, and passes lazy arguments to debug logging.

    .. change:: support configurable Shibuya documentation announcement banner
        :type: misc
        :pr: 941

        Allows setting the Shibuya documentation announcement banner via the
        ``ADVANCED_ALCHEMY_DOCS_ANNOUNCEMENT`` environment variable in Sphinx
        configuration.

    .. change:: verify Spanner BigIntBase sequence and IdentityBase DDL/DML compilation
        :type: misc
        :pr: 940

        Adds dialect compilation coverage and documentation for ``BigIntBase``
        sequence defaults and ``IdentityBase`` identity column DDL and DML
        compilation on Spanner, and raises the ``spanner`` optional dependency
        bound to ``sqlalchemy-spanner>=1.11.0``.

    .. change:: handle default_factory msgspec Struct dumps and generic or TypedDict to_schema targets
        :type: bugfix
        :pr: 939

        Evaluates ``default_factory`` defaults when ``exclude_defaults=True`` in
        ``schema_dump()`` for ``msgspec.Struct`` values while keeping the dump
        shallow so nested structs retain ``tag`` and ``rename`` metadata. Adds
        support for parameterized ``Struct`` and ``TypedDict`` targets (including
        ``Optional`` and ``Annotated`` wrappers) in
        :meth:`~advanced_alchemy.service.ResultConverter.to_schema`, preserves
        ``target_type(value)`` fallback coercion for plain types, and adds a
        fallback in ``get_type_adapter()`` for unhashable annotations.

    .. change:: optimize msgspec JSON encode/decode fast paths and binary callers
        :type: misc
        :pr: 938

        Streamlines ``MsgspecSerializer`` encode/decode fast paths (including
        custom type encoder prewalk detection) and avoids extra encoding copies for
        binary callers in cache serializers, repositories, and fixtures.

    .. change:: fix dataclass proxy checks, bound serializer cache, and guard shared caches
        :type: bugfix
        :pr: 937

        Delegates ``is_dataclass()`` to the standard library (returning ``False``
        for proxies that only expose ``__dataclass_fields__`` via ``__getattr__``),
        bounds the serializer cache size, and adds lock synchronization around
        shared caches and ``SingletonMeta`` (per-class lock) for free-threaded
        Python runtimes while keeping ``SQLAlchemySerializationPlugin`` picklable
        and deepcopy-safe.

    .. change:: narrow is_msgspec_struct TypeGuard and skip schema_dump for plain JSON
        :type: bugfix
        :pr: 936

        Narrows ``is_msgspec_struct`` to ``TypeGuard[Struct]``, skips redundant
        ``schema_dump`` conversions for plain JSON payloads, handles ``list``
        subclasses in Flask, Sanic, and Starlette JSON serializers, and adds
        compatibility shims in ``advanced_alchemy.typing``.

    .. change:: prefer matching filenames in nested fixture ZIP archives
        :type: bugfix
        :pr: 934

        Selects matching fixture filenames inside nested ZIP directories while
        ignoring macOS archive metadata entries such as ``__MACOSX/`` and
        AppleDouble ``._*`` files.

    .. change:: speed up mock repository instantiation
        :type: misc
        :pr: 927

        Replaces ``create_autospec`` with a lightweight class-based implementation
        in the mock repository to reduce test setup overhead.

    .. change:: bind repository TypeVars to repository protocols
        :type: bugfix
        :pr: 924

        Binds repository ``TypeVar`` parameters to the repository protocols and
        synchronizes protocol method signatures across sync and async variants.

    .. change:: finalize 1.13 release fixes, native SQLAlchemy utilities, performance improvements, and shell discovery
        :type: bugfix
        :pr: 921

        Fixes streaming session finalization across Starlette and Sanic (including
        rollbacks on mid-stream errors and commits when a session is opened inside
        a stream body), preserves default ``Mark.READ_ONLY`` on annotated DTO
        descriptors/properties when ``mark`` is omitted, isolates per-instance
        ``EncryptedString`` vault state across engines while delegating cache keys to
        SQLAlchemy ``ExternalType``, makes ``StoreModelMixin.expires_at`` nullable
        while treating exact expiration timestamps as expired, avoids eager engine
        creation in routing ``create_session_maker()`` calls across framework configs,
        uses SQLAlchemy ``make_url`` / ``duck_type_collection`` / ``local_table``
        and hot-path optimizations across ``FilterSet``, ``Vector``, hydration, and
        routing makers, and adds ``shell`` to ``[dependency-groups]`` alongside
        IPython install discoverability in ``alchemy shell``.
        Upgrade note: :attr:`~advanced_alchemy.extensions.litestar.store.StoreModelMixin.expires_at`
        is now ``Optional[datetime.datetime]`` (``nullable=True``) so entries without an
        expiration store ``NULL`` instead of ``datetime.max``; existing tables with
        ``NOT NULL`` ``expires_at`` columns should be altered to allow ``NULL`` before
        storing non-expiring entries.

    .. change:: propagate autocommit failures in Starlette and Litestar and unify extension helpers
        :type: bugfix
        :pr: 915

        Commits non-generator-managed Starlette sessions before sending
        ``http.response.start`` and propagates autocommit failures (with rollback,
        ``ERROR`` logging, and guaranteed session close) across Starlette, Litestar,
        and Sanic via shared session-finalization helpers, shares filter provider
        builders between FastAPI and Litestar, tightens deprecated Litestar filter
        alias warnings, and removes the unreleased ``sync_session_maker`` alias.

    .. change:: add interactive ``alchemy shell`` CLI command
        :type: feature
        :pr: 908

        Adds the ``shell`` command to the standalone and framework database CLI
        groups, launching IPython (or Python's standard REPL with ``--plain``)
        pre-populated with ``config``, ``engine``, ``session_maker``,
        ``get_session``, ``select``, ``run`` (for async configs), and discovered
        models for the selected ``--bind-key`` (supporting repeatable ``--import``
        flags for unimported model modules), using ``NullPool`` for non-memory async
        configs and disposing engine and routing pools safely on exit.

    .. change:: add opt-in environment variable and pyproject.toml configuration loaders
        :type: feature
        :pr: 907
        :issue: 373

        Adds opt-in :meth:`~advanced_alchemy.config.GenericSQLAlchemyConfig.from_env`
        and :meth:`~advanced_alchemy.config.GenericSQLAlchemyConfig.from_pyproject`
        classmethods on :class:`~advanced_alchemy.config.SQLAlchemyAsyncConfig` and
        :class:`~advanced_alchemy.config.SQLAlchemySyncConfig` to resolve unset
        scalar, engine, and Alembic settings from ``ADVANCED_ALCHEMY_*`` environment
        variables and ``[tool.advanced-alchemy]`` tables in ``pyproject.toml`` (also
        accepting ``[tool.advanced_alchemy]`` and ``[tool.alchemy]``), preserving
        explicit keyword arguments without reading ambient ``pyproject.toml`` files
        during plain config construction.

    .. change:: add AuditColumnsIndexed mixin with indexed audit timestamps
        :type: feature
        :pr: 906
        :issue: 382

        Adds the opt-in :class:`~advanced_alchemy.mixins.AuditColumnsIndexed`
        mixin subclassing ``AuditColumns`` with ``index=True`` on both
        ``created_at`` and ``updated_at``, exported from
        ``advanced_alchemy.mixins`` and ``advanced_alchemy.extensions.litestar.mixins``.

    .. change:: add DuckDB native Vector type and distance comparators
        :type: feature
        :pr: 904

        Compiles :class:`~advanced_alchemy.types.Vector` to native ``FLOAT[dim]``
        arrays (or ``FLOAT[]`` lists when ``dim`` is omitted) on DuckDB and maps
        ``cosine_distance``, ``l2_distance``, and ``max_inner_product`` to
        DuckDB's native ``array_*`` and ``list_*`` vector distance functions.
        Upgrade note: new DuckDB tables created with ``Vector`` now use native
        ``FLOAT[dim]``/``FLOAT[]`` storage instead of ``JSON``; existing ``JSON``
        columns remain readable as ``list[float]``, while distance comparators
        require migrating existing columns to ``FLOAT[dim]``/``FLOAT[]``.

    .. change:: optimize filter, upsert, and listener hot paths and simplify internals
        :type: misc
        :pr: 903

        Uses weak-keyed caches for ``StoredObject`` mapper inspection and ``FilterSet``
        path/hook resolution, streamlines multi-filter and upsert fallback hot paths,
        removes redundant commits inside managed transactions in ``SQLAlchemyStore``,
        emits caller-attributed deprecation warnings for legacy ``RoutingConfig`` fields,
        and removes dead mock-repository helpers.

    .. change:: harden cache invalidation, framework lifecycles, and 1.x deprecation shims
        :type: bugfix
        :pr: 902

        Queues repository cache invalidation before ``auto_commit`` flush/commit using
        the resolved primary key (including ``get_and_update`` and ``get_or_upsert``),
        fixes ``PasswordHash`` so ``HashedPassword`` and ``verify_and_update`` hashes
        are not double-hashed, aligns ``NO_VALUE`` with ``dogpile.cache``, fixes
        Litestar engine disposal and prefixed ``FilterSet`` dependency keys, guarantees
        FastAPI session cleanup and ``ServiceGroup`` config forwarding, prevents
        multi-config state/context key collisions in Starlette and Sanic, strips
        ``class_`` in both sync and async routing session makers, emits deprecation
        warnings for ``SentinelKwargs``, and hardens CLI config resolution.

    .. change:: fix Sanic session lifecycle, commit error handling, and request cleanup
        :type: bugfix
        :pr: 901
        :issue: 887

        Stores a real ``AsyncSession`` or ``Session`` lazily on ``request.ctx`` instead
        of eagerly storing an un-entered session context manager, propagates autocommit
        failures as 500 error responses (with rollback and ``ERROR`` logging) rather
        than returning silent 2xx responses, and registers ``http.lifecycle.complete``
        cleanup so streaming, WebSocket, and disconnected requests close any opened
        session.

    .. change:: let ExistsFilter propagate clause construction errors
        :type: bugfix
        :pr: 900
        :issue: 888

        Removes the broad exception fallback in :meth:`~advanced_alchemy.filters.ExistsFilter.get_exists_clause`
        so invalid models or subquery construction errors propagate like ``NotExistsFilter``.

    .. change:: redact encryption keys and credentials in repr, add engine-scoped lazy key resolution, and make vault mounting thread-safe
        :type: bugfix
        :pr: 899

        Omits encryption keys from ``EncryptedString``, ``EncryptedText``, and
        ``TOTPSecret`` ``repr()`` output and redacts credentials in SQLAlchemy and
        routing config ``repr()`` output so secrets never appear in Alembic migrations
        or logs, adds lazy key resolution via engine-scoped
        ``SQLAlchemy*Config(encryption_key=...)``, ``set_default_encryption_key()``,
        and ``ADVANCED_ALCHEMY_ENCRYPTION_KEY`` (raising on empty or missing explicit
        environment variables and requiring a configured key for ``TOTPSecret``),
        guards vault mounting and backend operations with a lock, and resolves
        ``PGCryptoBackend`` passphrases per execution and dialect without leaking
        stale passphrases across cached statements or engines.

    .. change:: convert repository results to dataclasses in to_schema
        :type: feature
        :pr: 886
        :issue: 871

        :meth:`~advanced_alchemy.service.ResultConverter.to_schema` now accepts
        standard-library and Pydantic dataclasses as ``schema_type`` for single
        items, :class:`~advanced_alchemy.service.OffsetPagination`, and
        :class:`~advanced_alchemy.service.CursorPagination`. Standard dataclasses
        use ``msgspec.convert`` when ``msgspec`` is installed (falling back to
        direct field extraction), while Pydantic dataclasses validate through
        Pydantic's ``TypeAdapter``.

    .. change:: stop reporting non-integrity StatementError subclasses as IntegrityError
        :type: bugfix
        :pr: 885
        :issue: 872
        :breaking:

        Non-integrity SQLAlchemy :class:`~sqlalchemy.exc.StatementError` subclasses
        (``OperationalError``, ``ProgrammingError``, ``DataError``,
        ``InterfaceError``, and plain ``StatementError``) now raise
        :class:`~advanced_alchemy.exceptions.RepositoryError` instead of
        :class:`~advanced_alchemy.exceptions.IntegrityError`. Only true constraint
        violations remain ``IntegrityError`` / ``DuplicateKeyError`` /
        ``ForeignKeyError``. Upgrade note: handlers catching ``IntegrityError``
        will no longer catch connection or query errors, and the Litestar exception
        handler maps them to HTTP 500 instead of 409.

    .. change:: use ANY/ALL array predicates by default on DuckDB and CockroachDB
        :type: feature
        :pr: 884
        :issue: 883

        ``prefer_any_dialects`` now defaults to
        ``("postgresql", "cockroachdb", "duckdb")`` so collection filters,
        ``delete_many``, and upsert matching use ``= ANY(:values)`` /
        ``!= ALL(:values)`` on DuckDB and CockroachDB as well as PostgreSQL,
        automatically falling back to ``IN`` / ``NOT IN`` when values require
        column bind processing (such as enum members or string IDs against a
        ``UUID`` column). Also avoids ``SAWarning`` when updating transient models
        with dict-keyed back-populated collections. Upgrade note: set
        ``prefer_any_dialects = ("postgresql",)`` on a repository subclass to keep
        ``IN (...)`` on DuckDB or CockroachDB. With contributions from
        `Yasser Ameur <https://github.com/Yasser-Ameur>`_.

    .. change:: exclude every value in NotInCollectionFilter with prefer_any
        :type: bugfix
        :pr: 880

        :class:`~advanced_alchemy.filters.NotInCollectionFilter` now compiles
        ``ALL(:values) != column`` instead of ``ANY(:values) != column`` when
        ``prefer_any=True``, so multi-value exclusions drop every matching row
        rather than only matching when a single value is passed. With
        contributions from `Kushagra Pratap Singh
        <https://github.com/kushagrapratapsingh>`_.

    .. change:: read the StoredObject and FileObject backend key without a registry lookup
        :type: bugfix
        :pr: 882
        :issue: 881

        ``repr()`` of :class:`~advanced_alchemy.types.file_object.StoredObject`,
        :attr:`~advanced_alchemy.types.file_object.StoredObject.storage_key`, and
        ``repr()``, equality, hashing and ``to_dict()`` of
        :class:`~advanced_alchemy.types.file_object.FileObject` use the backend key the
        object was created with instead of looking the backend up in the storage
        registry. Alembic autogenerate can now render a ``StoredObject`` column, and
        columns, tables and file objects can be printed, when no backend is registered
        under that key.

    .. change:: use DELETE ... RETURNING for delete_where and delete_many
        :type: bugfix
        :pr: 878
        :issue: 875

        :meth:`~advanced_alchemy.repository.SQLAlchemyAsyncRepository.delete_where`,
        :meth:`~advanced_alchemy.repository.SQLAlchemySyncRepository.delete_where`,
        :meth:`~advanced_alchemy.repository.SQLAlchemyAsyncRepository.delete_many`,
        and :meth:`~advanced_alchemy.repository.SQLAlchemySyncRepository.delete_many`
        now check ``dialect.delete_returning`` and table ``implicit_returning``
        instead of ``dialect.delete_executemany_returning``, execute a single
        ``DELETE ... RETURNING`` statement when no eager relationship loaders apply,
        and detach returned rows before commit so default sessions with
        ``expire_on_commit=True`` remain readable. Upgrade note: dialects with
        ``delete_returning=True`` (such as PostgreSQL, SQLite 3.35+, MariaDB,
        Oracle, and MSSQL) now execute ``DELETE ... RETURNING`` directly instead
        of a preceding ``SELECT`` when no eager relationship loaders apply. With
        contributions from `Aariv Patel <https://github.com/draarivpatel-ui>`_.

    .. change:: keep total count when a limit/offset page is past the last row
        :type: bugfix
        :pr: 866

        :meth:`~advanced_alchemy.repository.SQLAlchemyAsyncRepository.get_many_and_count`
        and :meth:`~advanced_alchemy.repository.SQLAlchemySyncRepository.get_many_and_count`
        (and ``list_and_count``) now issue a fallback ``COUNT(*)`` when the
        window-function path returns an empty page with ``offset > 0``, preserving
        the true total count instead of returning ``0``. With contributions from
        `Kushagra Pratap Singh <https://github.com/kushagrapratapsingh>`_.

    .. change:: raise MultipleResultsFoundError from in-memory get_one_or_none
        :type: bugfix
        :pr: 867

        :meth:`~advanced_alchemy.repository.memory.SQLAlchemyAsyncMockRepository.get_one_or_none`
        and :meth:`~advanced_alchemy.repository.memory.SQLAlchemySyncMockRepository.get_one_or_none`
        now raise :class:`~advanced_alchemy.exceptions.MultipleResultsFoundError`
        instead of :class:`~advanced_alchemy.exceptions.IntegrityError` when
        multiple rows match, matching the SQL repositories. With contributions
        from `Kushagra Pratap Singh <https://github.com/kushagrapratapsingh>`_.

    .. change:: export NO_VALUE and cache region protocols from the cache package
        :type: feature
        :pr: 865
        :issue: 864

        Re-exports :data:`~advanced_alchemy.cache.NO_VALUE`,
        :class:`~advanced_alchemy.cache.SyncCacheRegionProtocol`,
        :class:`~advanced_alchemy.cache.AsyncCacheRegionProtocol`, and
        :class:`~advanced_alchemy.cache.NullRegion` from ``advanced_alchemy.cache``
        so custom :class:`~advanced_alchemy.cache.CacheConfig` ``region_factory``
        implementations no longer need to import from the private
        ``advanced_alchemy.cache._null`` module. With contributions from
        `Osama Zuhdi Osama Quttenh <https://github.com/osamaps518>`_.

    .. change:: support query and read-only services in Litestar and FastAPI providers
        :type: feature
        :pr: 869 870
        :issue: 868

        :func:`~advanced_alchemy.extensions.litestar.providers.create_service_provider`,
        :func:`~advanced_alchemy.extensions.litestar.providers.create_service_dependencies`,
        :func:`~advanced_alchemy.extensions.fastapi.providers.provide_service`, and
        :meth:`~advanced_alchemy.extensions.fastapi.AdvancedAlchemy.provide_service`
        now support standalone
        :class:`~advanced_alchemy.service.SQLAlchemyAsyncQueryService`,
        :class:`~advanced_alchemy.service.SQLAlchemySyncQueryService`,
        :class:`~advanced_alchemy.service.SQLAlchemyAsyncRepositoryReadService`, and
        :class:`~advanced_alchemy.service.SQLAlchemySyncRepositoryReadService`
        targets. Query service providers instantiate targets via
        ``service_class.new(session=..., config=...)`` and raise
        :class:`~advanced_alchemy.exceptions.ImproperConfigurationError` when
        repository-only options (``statement``, ``error_messages``, ``load``,
        ``execution_options``, ``uniquify``, or ``count_with_window_function``) are
        supplied, with matching static typing overloads across both extensions.
        With contributions from `Osama Zuhdi Osama Quttenh
        <https://github.com/osamaps518>`_.

    .. change:: refine cursor token encryption, key derivation, and column validation
        :type: bugfix
        :pr: 857 863
        :issue: 858 859 860 861 862

        Encrypted cursor tokens (``encrypted=True``) now use AES-256-GCM behind the
        optional ``advanced-alchemy[cryptography]`` extra (raising
        :class:`~advanced_alchemy.exceptions.MissingDependencyError` when
        ``cryptography`` is not installed) while keeping core installs free of
        optional dependencies. Both direct :class:`~advanced_alchemy.filters.CursorFilter`
        calls and framework providers now derive signing and encryption keys
        consistently inside the cursor codec. Signed tokens issued by a direct
        ``CursorFilter(..., secret=...)`` and encrypted tokens issued on ``1.13.0b1``
        or ``1.13.0b2`` are rejected and must be reissued; signed tokens issued by the
        Litestar and FastAPI providers stay valid. Also rejects boolean cursor
        values for numeric columns, pages by boolean columns, orders ``Enum`` columns
        by their stored value in
        :meth:`~advanced_alchemy.filters.CursorFilter.paginate_items`, and
        deduplicates repeated key names in
        :func:`~advanced_alchemy.filters.normalize_cursor_keys` errors. With
        contributions from `Pavel Kirilin <https://github.com/s3rius>`_.

    .. change:: support OpenTelemetry through late-bound engine factories
        :type: feature
        :pr: 856
        :issue: 820

        :class:`~advanced_alchemy.config.SQLAlchemySyncConfig`,
        :class:`~advanced_alchemy.config.SQLAlchemyAsyncConfig`,
        :class:`~advanced_alchemy.routing.RoutingSyncSessionMaker`, and
        :class:`~advanced_alchemy.routing.RoutingAsyncSessionMaker` now resolve
        ``sqlalchemy.create_engine`` and
        ``sqlalchemy.ext.asyncio.create_async_engine`` when creating engines rather
        than at import time, so calling ``SQLAlchemyInstrumentor().instrument()``
        during application startup instruments all engines created by Advanced
        Alchemy, including routing groups. Adds an OpenTelemetry usage guide. With
        contributions from `Osama Zuhdi Osama Quttenh
        <https://github.com/osamaps518>`_.

    .. change:: fix Oracle JSON round trips
        :type: bugfix
        :pr: 854
        :issue: 853

        ``JsonB`` and ``ORA_JSONB`` encode values once, store Python ``None`` as
        SQL ``NULL``, and read large documents through BLOB transport. Upgrade
        note: Oracle 21c and later now emit native ``JSON`` columns instead of
        ``BLOB`` with a check constraint when supported by SQLAlchemy; pass
        ``ORA_JSONB(use_blob=True)`` to keep mapping an existing ``BLOB`` column.

    .. change:: add cursor (keyset) pagination
        :type: feature
        :pr: 852
        :issue: 564

        :class:`~advanced_alchemy.filters.CursorFilter` pages by the ordering keys of
        the last row a client saw, with the primary key appended as a tiebreaker,
        explicit NULL placement, and a ``limit + 1`` fetch that detects the last page.
        ``to_schema`` returns a :class:`~advanced_alchemy.service.CursorPagination`
        with ``next_cursor``, ``previous_cursor``, ``has_next``, and ``has_previous``
        when ``filters`` hold a ``CursorFilter``, and ``pagination_type="cursor"``
        types the result; calls without a ``CursorFilter`` keep returning
        ``OffsetPagination``. Tokens are bound
        to their ordering and can be signed, expire, or be encrypted.
        ``FilterConfig`` and ``FilterSet`` accept ``pagination_type="cursor"``, and
        the Litestar and FastAPI providers expose ``cursor``, ``pageSize``,
        ``orderBy``, and ``sortOrder`` with the existing sort allowlist and
        ``pagination_max_size``. Provider tokens are always signed: set
        ``pagination_cursor_secret`` once on the SQLAlchemy configuration, per
        filter configuration, or through the
        ``ADVANCED_ALCHEMY_PAGINATION_CURSOR_SECRET`` or ``SECRET_KEY`` environment
        variables. SQL and in-memory repositories reject conflicting
        pagination filters and count the full filtered set. With contributions
        from `Pavel Kirilin <https://github.com/s3rius>`_.

    .. change:: add optional pagination_max_size cap to FilterConfig and FilterSet
        :type: feature
        :pr: 850
        :issue: 849

        Adds an optional ``pagination_max_size`` key (defaulting to ``None``) to
        ``FilterConfig`` and ``FilterSet`` to enforce an upper bound on
        ``pageSize`` / ``page_size`` via OpenAPI ``maximum`` and framework
        validation (400 in Litestar, 422 in FastAPI, and ``ValueError`` on
        direct ``FilterSet`` instantiation). Also validates ``pagination_size``
        as a positive integer when building dependencies, clamps omitted
        defaults to ``pagination_max_size``, and raises
        ``ImproperConfigurationError`` when ``pagination_size`` exceeds
        ``pagination_max_size``.

    .. change:: declare reusable FilterSets with inferred relationship loading
        :type: feature
        :pr: 639 845

        ``FilterSet[Model]`` defines allowed query fields, custom filters, search,
        and sorting with double-underscore field parameters. Operators on one
        field match the same related row; different fields match independently.
        Repository and service reads infer relationship loading while preserving
        explicit loading options, pagination totals, and mock repository behavior.
        With contributions from `Morteza Karimi
        <https://github.com/MortezaKarimi77>`_.

    .. change:: add RelationshipFilter and relationship collection filtering
        :type: feature
        :pr: 639
        :issue: 364 505

        Adds :class:`~advanced_alchemy.filters.RelationshipFilter` for correlated
        ``EXISTS`` / ``NOT EXISTS`` filtering across one-to-many, many-to-one,
        many-to-many, self-referential, joined-table inheritance, and multi-hop
        relationships, alongside relationship attribute support in
        :class:`~advanced_alchemy.filters.InCollectionFilter` and
        :class:`~advanced_alchemy.filters.NotInCollectionFilter`, ``"relationship"``
        nodes (with ``allowed_relationships``, ``max_relationship_depth``,
        ``allowed_fields``, ``max_depth``, and ``strict`` validation guards)
        in :class:`~advanced_alchemy.filters.MultiFilter`,
        :class:`~sqlalchemy.orm.attributes.InstrumentedAttribute` field support in
        :class:`~advanced_alchemy.filters.SearchFilter` and
        :class:`~advanced_alchemy.filters.NotInSearchFilter`, and a suffix pattern
        fix for ``operators_map["iendswith"]``.

    .. change:: add get_or_none across repositories and services
        :type: feature
        :pr: 843
        :issue: 117

        Adds ``get_or_none`` to ``SQLAlchemyAsyncRepository``,
        ``SQLAlchemySyncRepository``, their protocols and mock counterparts, and
        ``SQLAlchemyAsyncRepositoryReadService`` /
        ``SQLAlchemySyncRepositoryReadService`` to return ``None`` instead of
        raising ``NotFoundError`` when no record matches, and fixes
        ``InMemoryStore.get_or_none`` miss handling.

    .. change:: support JSONL fixtures, streaming compression, and sharded rollover
        :type: feature
        :pr: 842

        Extends ``advanced_alchemy.utils.fixtures`` and ``database dump-data`` with
        JSON Lines support, chunked gzip/zip streaming, numbered fixture shards
        (``iter_fixture_sync`` / ``iter_fixture_async``, ``write_fixture_sync`` /
        ``write_fixture_async``), and streaming ``dump_tables`` queries. Renames
        ``open_fixture`` to ``open_fixture_sync`` with a deprecated alias kept
        until 2.0.

    .. change:: add typed Litestar submodule re-exports and exception handler safety
        :type: feature
        :pr: 822
        :issue: 504

        Adds lazy typed ``base``, ``exceptions``, ``filters``, ``mixins``,
        ``operations``, ``repository``, ``service``, ``types``, and ``utils``
        submodules under ``advanced_alchemy.extensions.litestar``, skips
        excluded DTO descriptors earlier, precomputes search field names in
        Litestar and FastAPI filter providers, and preserves user-configured
        ``exception_handlers``.

    .. change:: classify integrity errors by native SQLSTATE and driver error codes
        :type: feature
        :pr: 807 813 839 834 840
        :issue: 803 828 829 831

        Updates ``wrap_sqlalchemy_exception`` to classify integrity violations by
        driver SQLSTATE, native error codes, or error types before falling back to
        regex matching across PostgreSQL, CockroachDB, SQLite, MySQL, MariaDB,
        Oracle, DuckDB, and MSSQL.

    .. change:: add opt-in fractional-second precision to DateTimeUTC
        :type: feature
        :pr: 819
        :issue: 777

        Adds opt-in ``fsp`` (with ``precision`` alias) to ``DateTimeUTC`` to
        compile ``DATETIME(fsp)`` on MySQL/MariaDB and ``TIMESTAMP WITH TIME ZONE``
        on Oracle while emitting a deprecation warning when omitted on those
        dialects in 1.x.

    .. change:: auto-enable PostgreSQL enum migration detection in Alembic templates
        :type: feature
        :pr: 774
        :issue: 492

        Conditionally imports ``alembic_postgresql_enum`` in ``AlembicCommandConfig``
        and generated Alembic sync and asyncio ``env.py`` templates when installed,
        and includes ``alembic-postgresql-enum`` in the ``asyncpg``, ``psycopg``,
        and ``psycopg2`` extras. Upgrade note: newly generated migrations
        automatically detect PostgreSQL enum changes whenever
        ``alembic-postgresql-enum`` is present in the environment.

    .. change:: add CLI pyproject.toml config discovery and validation commands
        :type: feature
        :pr: 825
        :issue: 604

        Resolves ``alchemy`` configurations from ``--config``/``-c`` (before or
        after subcommands), ``ALCHEMY_CONFIG``, and ``pyproject.toml``, supporting
        colon/dotted targets and sync/async factory callables, alongside
        ``--validate-config`` and ``show-config``.

    .. change:: add expired-entry cleanup to the Litestar SQLAlchemy store
        :type: feature
        :pr: 788
        :issue: 787

        Adds ``SQLAlchemyStore.delete_expired()`` for periodic cleanup with both
        synchronous and asynchronous SQLAlchemy configurations. Cleanup removes
        expired rows in the store's exact namespace while preserving live entries,
        entries without an expiration time, and entries in other namespaces.
        The session guide documents how to call it on a recurring schedule.

    .. change:: add BcryptHasher password hashing backend
        :type: feature
        :pr: 789

        Adds an optional ``BcryptHasher`` backend for ``PasswordHash`` backed by
        ``bcrypt`` (installable via ``advanced-alchemy[bcrypt]``).

    .. change:: add Python 3.15 support
        :type: feature
        :pr: 818

        Adds Python 3.15 support.

    .. change:: harden SQLAlchemyDTO reflection and clause-element defaults
        :type: bugfix
        :pr: 846
        :issue: 236 238

        Updates ``SQLAlchemyDTO`` reflection to skip excluded or un-included
        foreign relationships and unreflectable descriptors while preserving
        self-referential nested filtering, and handles SQL clause-element defaults
        such as ``func.now()`` and ``null()``.

    .. change:: classify Cloud Spanner and CockroachDB integrity errors and decouple exception wrapping
        :type: bugfix
        :pr: 846
        :issue: 830

        Classifies Cloud Spanner ``orig.__cause__`` exceptions and constraint
        messages alongside ``"cockroachdb"`` dialect regex aliases, decouples
        ``wrap_sqlalchemy_exception`` classification from ``error_messages``, and
        passes bound dialect names from ``UniqueMixin`` and repository
        ``check_health``.

    .. change:: align ORA_JSONB and loader option checks with SQLAlchemy 2.1
        :type: bugfix
        :pr: 812 846
        :issue: 811

        Calls ``super().__init__(*args, **kwargs)`` in ``ORA_JSONB.__init__``,
        guards ``dialect.oracledb_ver`` access, replaces removed
        ``util.portable_instancemethod``, and uses public
        ``sqlalchemy.orm.interfaces.LoaderOption`` in repository utilities.

    .. change:: prevent filter dependency collisions in merged Litestar service bundles
        :type: bugfix
        :pr: 833
        :issue: 733

        Adds ``prefix`` support to ``DependencyDefaults`` and ``scoped_filters``
        / ``dep_defaults`` parameters to ``create_service_dependencies`` so
        merged routes keep distinct filter dependency keys.

    .. change:: register routing session listeners and fix Sanic and Starlette state keys
        :type: bugfix
        :pr: 827

        Registers timestamp, file-object, and cache listeners on
        ``RoutingSyncSessionMaker`` and ``RoutingAsyncSessionMaker``, fixes state
        key counter collisions in Sanic and Starlette extensions, and binds sync
        session dependencies in Sanic.

    .. change:: respect GUID binary=False on Oracle and export PGCryptoBackend and Vector in Alembic
        :type: bugfix
        :pr: 826

        Compiles ``GUID(binary=False)`` to ``CHAR(32)`` on Oracle, exports
        ``PGCryptoBackend`` from ``advanced_alchemy.types``, registers ``Vector``
        in Alembic migration templates, and simplifies ``SentinelMixin`` sentinel
        column registration.
        Upgrade note: existing Oracle schemas using ``GUID(binary=False)``
        previously received ``RAW(16)``; switch to ``GUID(binary=True)`` if the
        existing column is ``RAW(16)``.

    .. change:: remove deprecated declarative_mixin decorator
        :type: bugfix
        :pr: 805
        :issue: 804

        Removes ``@declarative_mixin`` from built-in mixins, Litestar
        session/store models, and tests for SQLAlchemy 2.1 compatibility.

    .. change:: use distinct parameter names for date-filter dependencies
        :type: bugfix
        :pr: 814
        :issue: 791

        Uses distinct ``created_at_before``/``created_at_after`` and
        ``updated_at_before``/``updated_at_after`` parameter names in Litestar
        and FastAPI filter providers while keeping public query aliases intact.

    .. change:: align filter class names on the ``*Filter`` convention
        :type: misc
        :pr: 852

        :class:`~advanced_alchemy.filters.LimitOffsetFilter`,
        :class:`~advanced_alchemy.filters.OrderByFilter`,
        :class:`~advanced_alchemy.filters.BeforeAfterFilter`,
        :class:`~advanced_alchemy.filters.OnBeforeAfterFilter`, and
        :class:`~advanced_alchemy.filters.InCollectionFilter` are the class
        names, matching every other filter and SQLSpec. ``LimitOffset``,
        ``OrderBy``, ``BeforeAfter``, ``OnBeforeAfter``, and ``CollectionFilter``
        still import and type-check as the same classes, emit a
        ``DeprecationWarning`` when accessed, and are removed in 2.0.

    .. change:: update documentation pipeline, canonical URLs, and usage guides
        :type: misc
        :pr: 782 838 841 847
        :issue: 200 359 436 734 778

        Reorganizes usage guides with doctree-generated ``llms.txt`` and
        ``llms-full.txt`` exports, updates canonical URLs to
        ``https://advanced-alchemy.litestar.dev/latest/``, documents
        ``count_with_window_function`` behavior and the planned 2.0 default
        change, adds nested ``SQLAlchemyDTO``, many-to-many linking, and Python
        ``Enum`` ``values_callable`` examples, and clarifies correlated
        ``EXISTS`` filtering.

    .. change:: coordinate shared-session services with ServiceGroup
        :type: feature
        :pr: 722

        ``ServiceGroup`` collects annotated services on one session, with Litestar
        and FastAPI dependency providers. Managed groups enter nested groups and
        custom service factories, forward supported options, and unwind acquired
        contexts with the original exception when initialization fails. Direct
        construction binds service constructors to a caller-owned session.

    .. change:: configure field filtering and sorting
        :type: feature
        :pr: 639 844

        ``filter_fields`` and ``sort_fields`` configure model-aware query filters
        and repeatable ``orderBy`` parameters in Litestar and FastAPI. Filters can
        traverse relationships, and sorting supports dotted to-one paths. Mock
        repositories support relationship filtering and ordering with pagination
        totals matching SQL. The helper APIs use field-oriented names, including
        ``FilterOperator``, ``FilterFieldSpec``, and ``resolve_filter_fields``.

    .. change:: preserve custom service constructors and SQL expression parity
        :type: bugfix
        :pr: 824

        Inherited service ``new()`` factories preserve custom constructors that
        accept the existing service options; model and repository overrides are
        forwarded only when supplied. Mock repositories match SQL for NULL
        comparisons, escaped LIKE expressions, and scalar arithmetic predicates.

    .. change:: preserve ORM delete behavior and query count configuration
        :type: bugfix
        :pr: 824

        ``delete_many`` and ``delete_where`` use ORM deletion for models requiring
        delete cascades, stored-object cleanup, joined-table inheritance, or custom
        delete listeners. These paths can issue more statements than bulk deletion.
        Query repositories use a window count when ``count_with_window_function``
        is true and separate queries when false, except on Spanner, which uses
        separate queries. Custom repository implementations should provide
        ``set_primary_key_value`` alongside the existing primary-key helpers.

    .. change:: partial update hydration and single-query service updates
        :type: bugfix
        :pr: 824

        ``Service.update`` now builds the update model with
        ``partial_model_from_dict`` so omitted fields stay unset instead of being
        filled with constructor defaults, fixing ``MappedAsDataclass`` and SQLModel
        table models where defaults overwrote stored values or required fields raised
        ``TypeError``. Models that define their own ``__init__`` keep calling it so
        constructor-derived attributes are still applied. ``Service.update(item_id=...)``
        delegates directly to ``Repository.update``, removing a duplicate ``SELECT``,
        and ``item_id`` takes precedence over an identifier present in the payload.

    .. change:: mock repository filter parity
        :type: bugfix
        :pr: 824

        ``SQLAlchemyAsyncMockRepository`` and ``SQLAlchemySyncMockRepository`` support
        ``NotInCollectionFilter``, ``NotInSearchFilter``, ``ComparisonFilter``,
        ``ExistsFilter``, ``NotExistsFilter``, ``MultiFilter``, ``between()``, and
        ``is_(None)``. ``LimitOffsetFilter`` slices ``offset:offset + limit``, ``BeforeAfterFilter``
        applies both bounds, and ``get_many_and_count`` returns the count before
        pagination. Unsupported SQL expressions now raise ``RepositoryError`` instead of
        returning unfiltered rows, so tests that relied on the previous results may
        need to be updated.

    .. change:: infer service model and repository types from generic parameters
        :type: feature
        :pr: 824

        ``SQLAlchemyAsyncRepositoryService[Model]`` and
        ``SQLAlchemySyncRepositoryService[Model]`` subclasses no longer need an inline
        ``repository_type``; the model and a default repository are inferred from the
        generic parameters, and ``model_type=`` / ``repository_type=`` can be passed
        when instantiating directly. To type custom repository methods, pass the
        repository as the second generic parameter, for example
        ``SQLAlchemyAsyncRepositoryService[Widget, WidgetRepository]``.

.. changelog:: 1.12.0
    :date: 2026-10-19

    .. change:: per-dialect optimal upsert_many (MERGE / ON CONFLICT / INSERT OR UPDATE)
        :type: feature
        :pr: 740

        ``Repository.upsert_many`` and ``Service.upsert_many`` now dispatch to the
        most efficient native upsert primitive supported by the active dialect when
        ``match_fields`` maps to a primary key, unique constraint, or unique index:
        ``INSERT … ON CONFLICT DO UPDATE`` on PostgreSQL / CockroachDB / SQLite /
        DuckDB / MySQL / MariaDB, ``MERGE`` on Oracle / MSSQL, and
        primary-key ``INSERT OR UPDATE … THEN RETURN`` on Spanner — compiled to
        one statement per dialect-sized chunk.

    .. change:: add nulls placement to OrderBy
        :type: feature
        :pr: 783

        Adds an optional ``nulls`` parameter (``"first"`` or ``"last"``) to
        ``OrderBy`` to control where ``NULL`` rows sort across dialects. Dialects
        with native ``NULLS FIRST`` / ``NULLS LAST`` syntax emit the clause
        directly, while MySQL, MariaDB, and SQL Server emulate non-default
        placements with a leading ``CASE WHEN col IS NULL`` sort key. The
        in-memory mock repository and Litestar/FastAPI filter providers (via
        ``sort_nulls``) also support the option.

    .. change:: escape LIKE wildcards in SearchFilter values
        :type: bugfix
        :pr: 781

        Adds an opt-in ``escape_wildcards`` flag to ``SearchFilter`` and
        ``NotInSearchFilter`` (along with public ``LIKE_ESCAPE_CHAR`` and
        ``escape_like_value()`` helpers) so ``%`` and ``_`` in search strings
        match literally when enabled. The in-memory mock repository and
        Litestar/FastAPI filter providers (via ``search_escape_wildcards``)
        honor the flag as well.

    .. change:: unify filter provider naming and route isolation
        :type: bugfix
        :pr: 798

        Isolates generated filter dependency aggregates and cache keys per
        configuration across Litestar and FastAPI routes so one route's query
        parameters or pagination defaults do not bleed into another. Both
        integrations also now accept ``alias_generator`` naming presets
        (``"snake_case"``, ``"camel_case"``) or a custom callable to customize
        query parameter names.

    .. change:: stop calling deprecated set_async_context internally
        :type: bugfix
        :pr: 816
        :issue: 815

        Removes internal calls to the deprecated ``set_async_context`` no-op from
        core configs and the Litestar, Flask, Sanic, and Starlette integrations so
        providing a session no longer emits a ``DeprecationWarning`` on every
        request.

    .. change:: propagate Alembic configuration options in CLI commands
        :type: bugfix
        :pr: 792

        Propagates ``bind_key``, ``version_table_schema``, ``render_as_batch``,
        ``compare_type``, and ``user_module_prefix`` from ``AlembicAsyncConfig``
        and ``AlembicSyncConfig`` when constructing the Alembic ``Config`` in
        ``AlembicCommands``.

    .. change:: resolve dialect from routed session bindings
        :type: bugfix
        :pr: 794
        :issue: 793

        Updates repository initialization to fall back to
        ``session.get_bind().dialect`` when ``session.bind`` is ``None``, fixing
        ``AttributeError`` when using ``AsyncSession`` or ``Session`` instances
        backed by routing session makers.

    .. change:: support plain DeclarativeBase models in ModelProtocol
        :type: bugfix
        :pr: 769 796
        :issue: 768

        Declares ``__table__`` and ``__mapper__`` as ``ClassVar`` on
        ``ModelProtocol``, ``BasicAttributes``, and ``SQLModelBaseLike`` while
        omitting ``ClassVar`` from ``__name__``, allowing models built on plain
        SQLAlchemy ``DeclarativeBase`` to satisfy ``ModelProtocol`` under both
        mypy and pyright.

    .. change:: remove unreachable protocol and base-type entries from default type_annotation_map
        :type: bugfix
        :pr: 771 775
        :issue: 477 772

        Removes the unreachable ``DataclassProtocol: JsonB`` and
        ``msgspec.Struct: JsonB`` entries from the default ``type_annotation_map``
        in ``create_registry()``, since SQLAlchemy resolves mapped annotations by
        exact type identity rather than structural or supertype matching. Concrete
        dataclasses and ``msgspec.Struct`` subclasses should be registered via
        ``custom_annotation_map``.

    .. change:: correct CLI configuration class and parameter names in docs
        :type: misc
        :pr: 776
        :issue: 728

        Updates the CLI usage documentation and global options table to reference
        ``SQLAlchemySyncConfig`` / ``SQLAlchemyAsyncConfig`` and
        ``connection_string``.

.. changelog:: 1.11.0
    :date: 2026-05-30

    .. change:: harden crypto column types and add TOTP and one-time-code storage
        :type: feature
        :pr: 758

        Corrects ``PGCryptoBackend`` so encryption and decryption run server-side
        via ``bind_expression``/``column_expression`` (``pgp_sym_encrypt`` /
        ``pgp_sym_decrypt``), round-tripping correctly on PostgreSQL with the
        ``pgcrypto`` extension enabled. Deprecates the random default encryption key:
        constructing ``EncryptedString``/``EncryptedText`` without a ``key`` now
        warns, since the random default changed per process restart and left rows
        undecryptable. ``PasswordHash`` gains rehash-on-verify via
        ``HashedPassword.verify_and_update`` (backends gained ``needs_rehash``). Adds
        two new column types: ``TOTPSecret`` (a base32 TOTP secret encrypted at rest
        with a pyotp-backed provider exposing ``now``/``verify``/``provisioning_uri``
        and a ``generate_totp_secret`` helper) and ``OneTimeCode`` (a code hashed in
        a JSON column that also tracks expiry, single-use redemption, and wrong-guess
        lockout, with a ``generate_one_time_code`` helper). Adds the
        ``cryptography`` and ``pyotp`` optional-dependency extras; ``FernetBackend``
        now raises ``MissingDependencyError`` when ``cryptography`` is absent.

    .. change:: add configurable schema dump settings
        :type: feature
        :pr: 750

        Adds ``SchemaDumpConfig`` for service input conversion, allowing schema
        dumping behavior to be configured once on a service or overridden for a
        single write operation. Pydantic, msgspec, attrs, and dataclass inputs
        now flow through the shared ``schema_dump()`` utility, with options for
        excluding unset values, ``None`` values, defaults, and sentinel values
        while preserving the existing partial-update defaults.

    .. change:: deprecate DictProtocol
        :type: misc
        :pr: 757
        :issue: 583

        Deprecates ``advanced_alchemy.typing.DictProtocol`` and schedules it
        for removal in 2.0. Runtime code should rely on ``has_dict_attribute()``
        or direct ``__dict__`` duck typing instead of Protocol-based instance
        checks.

    .. change:: add choices and boolean filters
        :type: feature
        :pr: 723
        :issue: 72

        Adds ``ChoicesFilter`` for matching fields against a collection of
        allowed values and ``BooleanFilter`` for optional boolean query
        parameters. Both filters are exported through the public filter API and
        included in ``FilterMap`` for framework integration.

    .. change:: add dialect-aware vector columns
        :type: feature
        :pr: 739

        Adds ``Vector`` as a portable column type that selects the native vector
        implementation for Oracle 23ai and PostgreSQL/CockroachDB when
        available, and falls back to JSON storage elsewhere. Returned vector
        values are normalized to ``list[float]`` so callers can use one API
        across supported dialects.

    .. change:: add vector distance operators for similarity search
        :type: feature
        :pr: 756

        Adds ``cosine_distance``, ``l2_distance``, ``l1_distance``, and
        ``max_inner_product`` comparator methods to the ``Vector`` type so a
        vector column can be ordered by similarity directly. Each compiles to
        native SQL per dialect — pgvector operators on PostgreSQL/CockroachDB
        and ``VECTOR_DISTANCE`` on Oracle 23ai — and raises a clear
        ``NotImplementedError`` on JSON-fallback dialects.

    .. change:: use native Oracle JSON when available
        :type: feature
        :pr: 741

        Updates ``ORA_JSONB`` to prefer SQLAlchemy's native Oracle JSON type on
        Oracle 21c and newer when running with SQLAlchemy 2.1 or newer, while
        keeping the existing BLOB plus ``IS JSON`` check-constraint fallback for
        older SQLAlchemy or Oracle versions. ``JsonB`` is also exposed in the
        Alembic migration templates.

    .. change:: add Oracle 23c-aware boolean columns
        :type: feature
        :pr: 742

        Adds ``Bool`` as a dialect-aware boolean type that uses native Oracle
        ``BOOLEAN`` support on Oracle 23c with SQLAlchemy 2.1 or newer, and
        keeps the existing SQLAlchemy boolean behavior everywhere else. The new
        type is exported from ``advanced_alchemy.types`` and added to the
        Alembic migration templates.

    .. change:: update Litestar parameter declarations
        :type: feature
        :pr: 746

        Updates Litestar integration code to use the newer parameter marker
        declarations introduced by recent Litestar releases, replacing
        deprecated parameter specification patterns.

    .. change:: support Typer 0.26 in the FastAPI CLI integration
        :type: bugfix
        :pr: 748

        Adapts FastAPI CLI registration for Typer 0.26 and newer, where Typer
        no longer accepts external Click command groups directly. The FastAPI
        extension now bridges the existing Click migration command group through
        Typer while preserving both ``database`` and ``db`` command names.

    .. change:: correct Litestar server-side session backend docs
        :type: bugfix
        :pr: 749
        :issue: 707 745

        Corrects the Litestar server-side session guide to show both supported
        database-backed wiring styles: registering ``SQLAlchemyStore`` under the
        session store name, or wiring ``SessionMiddleware`` with an explicit
        ``SQLAlchemyAsyncSessionBackend``. The examples are now executable docs
        coverage so the documented session rows are verified against the
        database.

    .. change:: index repository classes in intersphinx inventories
        :type: bugfix
        :pr: 751
        :issue: 729

        Fixes the repository reference page so repository classes are included
        in the generated ``objects.inv`` inventory for downstream Sphinx
        projects. The memory repository classes are now documented as well, and
        malformed deprecation directives in memory repository docstrings were
        corrected for warning-free docs builds.

    .. change:: extract provider dependency utilities
        :type: misc
        :pr: 721
        :issue: 602

        Moves shared framework dependency helpers into
        ``advanced_alchemy.utils.dependencies``. Litestar and FastAPI provider
        generation now share the same primitives while preserving framework
        specific dependency caches and normalizing multi-field sort defaults
        before building ``OrderBy`` filters.

    .. change:: document GUID storage and UUIDv7 usage
        :type: misc
        :pr: 743

        Expands the GUID documentation with Oracle storage details and guidance
        for using UUIDv7 primary keys where time-ordered identifiers improve
        index locality.

    .. change:: document custom non-autogenerated primary keys
        :type: misc
        :pr: 754
        :issue: 649

        Documents how to compose ``DefaultBase`` with ``AuditColumns`` when a
        model needs caller-supplied primary keys instead of autogenerated
        identifiers, including string and integer primary-key examples.

    .. change:: allow delete_many to accept model instances
        :type: feature
        :pr: 752
        :issue: 654

        Updates ``SQLAlchemyAsyncRepositoryService.delete_many`` and
        ``SQLAlchemySyncRepositoryService.delete_many`` to accept model instances
        in addition to raw primary-key values, extracting primary keys per item so
        calls can pass model instances or a mix of instances and IDs.

    .. change:: document mixin column ordering
        :type: misc
        :pr: 753
        :issue: 584

        Adds documentation for the ``sort_order`` values used by Advanced
        Alchemy mixins so users can understand the physical column order
        produced for newly-created tables.

.. changelog:: 1.10.0
    :date: 2026-05-23

    .. change:: configurable serialization with Protocol-based architecture
        :type: feature
        :pr: 716

        Adds ``advanced_alchemy.utils.serialization`` as the canonical home for
        JSON serialization, schema dumping, and schema/type guards. JSON
        encoding can now use msgspec, orjson, or the standard library with
        configurable type encoders, reversible complex-type markers, and
        Litestar encoder/decoder integration.

    .. change:: update Litestar integrations to new-style parameter markers
        :type: feature
        :pr: 736

        Updates the Litestar extension and examples to use Litestar's new
        parameter marker style for generated dependency and filter parameters.

    .. change:: add UUID6 and UUID7 support based on Python version
        :type: feature
        :pr: 714
        :issue: 713

        Adds UUID6 and UUID7 primary-key support, using the standard library
        implementation when available and falling back to the existing
        compatibility dependency on older Python versions.

    .. change:: deprecate `list()`/`list_and_count()`
        :type: feature
        :pr: 706

        Adds ``get_many()`` and ``get_many_and_count()`` as the preferred APIs
        across repositories, services, memory repositories, query repositories,
        and cache managers. The older ``list()`` and ``list_and_count()`` names
        remain available as deprecation wrappers until 2.0.

    .. change:: configure repository caching from SQLAlchemy configs
        :type: feature
        :pr: 731
        :issue: 730

        Adds ``cache_config`` and ``cache_manager`` support to SQLAlchemy config
        objects. Configured cache managers are stored in ``session.info`` so
        repositories created from config-managed sessions pick up caching
        consistently, including when ``session_config.info`` is explicitly
        ``None``.

    .. change:: migrate object storage tests to rustfs
        :type: misc
        :pr: 732

        Replaces the MinIO-backed object storage test setup with
        pytest-databases RustFS fixtures and updates local ``FileObject``
        examples to use the RustFS defaults.

    .. change:: register session listeners in framework extension configs
        :type: bugfix
        :pr: 712
        :issue: 709

        Framework extension configs now delegate session-maker creation through
        the shared configuration layer so file-object, timestamp, and cache
        listeners are registered consistently. This fixes cases where
        ``FileObject`` metadata could be saved while the actual file content was
        not persisted.

    .. change:: docs preview workflow
        :type: bugfix
        :pr: 718

        Fixes the docs preview workflow so pull-request documentation previews
        are published reliably for review.

    .. change:: centralize optional-dependency typing shims
        :type: misc
        :pr: 719

        Consolidates optional-dependency feature flags and stub types into the
        public ``advanced_alchemy.typing`` module and updates internal imports
        to avoid service-specific private typing shims.


.. changelog:: 1.9.3
    :date: 2026-04-08

    .. change:: prevent session cleanup from masking original exceptions
        :type: bugfix
        :pr: 704
        :issue: 705

        - Replace `BaseHTTPMiddleware` with pure ASGI `SessionMiddleware` in Starlette/FastAPI extension — fixes timing issue where `response_status` wasn't set before generator cleanup
        - Protect session cleanup (commit/rollback/close) across **all** framework extensions so cleanup failures never mask the original route handler exception
        - Each cleanup operation is individually wrapped; when an original exception exists, cleanup errors are logged but suppressed


.. changelog:: 1.9.2
    :date: 2026-04-03

    .. change:: InvalidRequestError when calling create_session_maker
        :type: bugfix
        :pr: 701

        Fixes `sqlalchemy.exc.InvalidRequestError: No such event 'before_flush' for target 'async_sessionmaker(...)'` raised when calling `SQLAlchemyAsyncConfig.create_session_maker()`


.. changelog:: 1.9.1
    :date: 2026-03-26

    .. change:: add missing Any import to alembic migration templates
        :type: bugfix
        :pr: 697

        The try/except ImportError fallback for optional password hashers (Argon2Hasher, PasslibHasher, PwdlibHasher) used `Any` as a type placeholder, but `Any` was never imported. This caused a NameError when running migrations without optional dependencies installed.


.. changelog:: 1.9.0
    :date: 2026-03-24

    .. change:: add SQLModel compatibility
        :type: feature
        :pr: 686

        SQLModel ``table=True`` models now work with Advanced Alchemy repositories and
        services without requiring Advanced Alchemy base classes. This release also adds
        ``model_to_dict()`` and updates schema detection so mapped SQLModel objects are
        handled as ORM models instead of transfer schemas.

    .. change:: add pre-release version support
        :type: feature
        :pr: 678

        Adds PEP 440 pre-release support to the release workflow. ``bump-my-version``,
        ``make pre-release``, and ``tools/prepare_release.py`` now understand alpha,
        beta, and release-candidate versions and can mark GitHub draft releases as
        prereleases.

    .. change:: add composite primary key support
        :type: feature
        :pr: 640
        :issue: 189

        Adds composite primary key support throughout the repository and service layers.
        Tuple and mapping primary-key inputs are now supported for lookup and delete
        operations, including MSSQL-compatible filtering for bulk operations.

    .. change:: refactor serializers & code cleanup
        :type: feature
        :pr: 661
        :issue: 606, 651

        Refactors repository and cache serialization helpers into shared utilities,
        reduces duplication in the repository layer, and fixes related issues around
        exception classification, optional Alembic imports, and DTO descriptor
        inspection.

    .. change:: add support .csv files for open_fixture
        :type: feature
        :pr: 615
        :issue: 536

        Add comprehensive CSV support to ``open_fixture()`` and
        ``open_fixture_async()``, expanding fixture loading beyond JSON to include
        comma-separated value files.

    .. change:: initial support for dogpile caching
        :type: feature
        :pr: 636

        Introduce support for dogpile caching, including a new caching configuration and a null region implementation for scenarios where caching is disabled or dogpile.cache is not installed. Add unit tests to validate the caching behavior and configuration options.


    .. change:: add read/write replica routing support
        :type: feature
        :pr: 635

        Adds automatic query routing between primary and replica database
        connections. ``RoutingSession`` and ``RoutingAsyncSession`` now route
        reads to replicas, keep writes on the primary, support explicit
        ``primary_context()`` and ``replica_context()`` overrides, and integrate
        with the Litestar, FastAPI, Starlette, Flask, and Sanic extensions.

    .. change:: add NullFilter/NotNullFilter and with_for_update to get_one methods
        :type: feature
        :pr: 638
        :issue: 187, 488, 623

        Adds ``NullFilter`` and ``NotNullFilter`` for ``IS NULL`` and ``IS NOT
        NULL`` conditions, and extends ``get_one()`` and ``get_one_or_none()``
        in the repository and service layers with ``with_for_update`` support
        for API parity with ``get()``.

    .. change:: add `was_attribute_set()` guard to relationship loop in `update()`
        :type: bugfix
        :pr: 685

        Fixes partial updates with model instances where SQLAlchemy-initialized
        relationship attributes could be mistaken for explicit values and
        written back to the database. The relationship update loop now uses the
        same ``was_attribute_set()`` guard as the column loop so only
        explicitly assigned relationship values are copied during ``update()``.

    .. change:: nullable relationship detection and FileObject nested metadata
        :type: bugfix
        :pr: 679
        :issue: 227, 676

        Fixes nullable one-to-one DTO detection by correctly handling inverse
        scalar relationships, and fixes ``FileObject`` uploads by JSON
        serializing non-string obstore metadata values before they are passed to
        ``put()``.

    .. change:: make `model_from_dict` model parameter positional-only
        :type: bugfix
        :pr: 673
        :issue: 668

        Makes the ``model`` parameter positional-only in ``model_from_dict()``
        so payloads containing a ``"model"`` key do not conflict with the
        function signature. Service-layer call sites now use the positional
        form.

    .. change:: use typing.List to avoid list() method shadowing on Python 3.14
        :type: bugfix
        :pr: 674
        :issue: 659

        Replaces bare ``list[...]`` annotations with ``typing.List[...]`` in
        classes that also define a ``list()`` method. This avoids Python 3.14
        lazy annotation evaluation resolving ``list`` to the method instead of
        the builtin type.

    .. change:: isolate in-filter query params for multi-field depende…
        :type: bugfix
        :pr: 667
        :issue: 666

        Fixes a Litestar dependency collision where multiple ``*In`` query
        parameters generated by ``create_service_dependencies()`` could
        overwrite each other. Each generated in/not-in filter provider now
        binds its own query parameter name so fields like ``firstNameIn`` and
        ``lastNameIn`` remain independent.

    .. change:: Ensure ORM descriptor fields are not evaluated during DTO creation
        :type: bugfix
        :pr: 664
        :issue: 578, 646

        Fix #646.

        When processing property fields on SQLAlchemy models for the Litestar DTO, there was sometimes unexpected behaviour caused by the inspecting code evaluating the ORM descriptors such as `hybrid_property`.

        Fix this behaviour by skipping all known ORM fields (as reported by the ORM), and not using `inspect.getmembers`.

    .. change:: recursively convert nested dicts in model_from_dict
        :type: bugfix
        :pr: 637
        :issue: 556

        Fixes a regression where ``service.create()`` failed when relationship
        data was provided as nested dictionaries. ``model_from_dict()`` now
        detects relationship attributes and recursively converts nested
        dictionaries or lists of dictionaries into the appropriate related model
        instances while preserving existing non-nested behavior.

    .. change:: add click compatibility layer for CLI alias support
        :type: bugfix
        :pr: 645
        :issue: 644

        Adds a Click compatibility layer so CLI alias support works with plain
        Click and with older ``rich-click`` versions that do not accept the
        ``aliases`` parameter on command groups. The new helper provides
        ``AliasedGroup`` and wrapper decorators used across the core, FastAPI,
        Flask, and Litestar CLI integrations.

    .. change:: resolve session lifecycle timing with generator dependencies
        :type: bugfix
        :pr: 648
        :issue: 647

        Fixes the FastAPI and Starlette session lifecycle conflict that could
        leave asyncpg connections unreturned to the pool when generator-based
        ``provide_service()`` dependencies were cleaned up after middleware had
        already closed the session. Generator-managed sessions are now marked so
        middleware records response status but skips cleanup, allowing the
        generator to handle commit, rollback, and close at the correct time.

    .. change:: complete SQLAlchemy inheritance pattern support (STI, JTI, CTI)
        :type: bugfix
        :pr: 611

        Completes SQLAlchemy inheritance handling in ``CommonTableAttributes`` so
        single-table, joined-table, and concrete-table inheritance patterns are
        all supported correctly. The implementation now detects STI subclasses,
        suppresses table generation for them when appropriate, and preserves
        proper table naming behavior for joined and concrete inheritance models.

        Supersedes PR #600

    .. change:: add a call `set_async_context` to `_get_session_from_request` in Sanic extension
        :type: bugfix
        :pr: 643

        Sanic now mirrors the other framework extensions by calling
        ``set_async_context()`` in ``_get_session_from_request()`` after loading
        or creating the session. This keeps async-context detection consistent
        across integrations.

    .. change:: linting changes related to latest Starlette
        :type: bugfix
        :pr: 634

        Update the codebase to align with the latest changes in Starlette, ensuring compatibility and addressing type checking issues.


.. changelog:: 1.8.2
    :date: 2025-12-12

    .. change:: add `db` group alias
        :type: feature
        :pr: 622

        Add a `db` shorthand alias to the `database` group.  This allows `litestar|alchemy db` or `litestar|alchemy database` to work interchangeably.

    .. change:: import error while generating migrations
        :type: bugfix
        :pr: 630

        Fixes `passlib` and `pwdlib` import errors while creating migrations

        Cause:
        We added the `sa.PasslibHasher = PasslibHasher` and `sa.PwdlibHasher = PwdlibHasher` types in `script.py.mako`. As a result, when a user installs only Advanced Alchemy and creates a migration, these files are imported. Since they reference types from `passlib` and `pwdlib`, which are not installed by default, the import fails and triggers this error.

    .. change:: add missing type parameter to AsyncServiceT_co and SyncServiceT_co
        :type: bugfix
        :pr: 612

        Discovered a runtime issue with an inconsistent type declaration when upgrading a litestar project to use version 1.8.0 introduced


.. changelog:: 1.8.1
    :date: 2025-12-06

    .. change:: pin default installed python to 3.10
        :type: bugfix
        :pr: 601

        Update the installation process to set the default Python version to 3.10 instead of 3.9.

        There are some testing & docs packages we use that are causing issues.  We can pin 3.10 until 3.9 support is removed.  There is still a CI tests for 3.9

    .. change:: adding string representation to PasswordHash and EncryptedString
        :type: bugfix
        :pr: 598
        :issue: 596

        Add string representation while generating migrations for models with `PasswordHash` or `EncryptedString` columns.

    .. change:: error message handling and isolation in repositories
        :type: bugfix
        :pr: 605
        :issue: 597

        Correct error message retrieval and ensure that error message overrides are isolated for different repository instances. This improves the clarity and reliability of error messages across the application.

    .. change:: correct race condition in `with_for_update`
        :type: bugfix
        :pr: 607

        This corrects an issue in the `with_for_update` behavior:

        - Before the change, passing `with_for_update` to service.update() or repository.update() only affected the post-flush session.refresh() call. The row that gets copied and mutated was always retrieved with a plain SELECT, so two concurrent writers could both read the same version
        - Now the `with_for_update` flag is honored when the row is first fetched (both in the  service’s item_id branch and inside SQLAlchemyAsyncRepository.get()). When you call  service.update(..., with_for_update=True) (or pass the richer dict form/ForUpdateArg), the initial SELECT ... FOR UPDATE runs, so the session holds the expected lock before any field copying or merges occur.


.. changelog:: 1.8.0
    :date: 2025-10-28

    .. change:: ensure `has_dict_attribute` checks for `__dict__` attribute
        :type: bugfix
        :pr: 579

        The previous implementation used `isinstance` against the `DictProtocol` type returned `True` for any object.
        The `isinstance` call is replaced with `hasattr` (which should also be faster). With this change, I believe the `DictProtocol` class could also be removed, but I kept the changes to a minimum.

    .. change:: adding string representation to StoredObject
        :type: bugfix
        :pr: 582

        Issues running migration created for `advanced_alchemy.types.FileObject` column on a model.

    .. change:: surface FileObject session errors; align commit/rollback semantics
        :type: bugfix
        :pr: 580
        :issue: 543

        - Previously save/delete failures were only logged, so callers believed commits succeeded when storage ops had already failed.
        - Sync commit: processes saves sequentially, then deletes. Logs failures with tracebacks and re-raises. Ignores FileNotFoundError on delete. Stops on first save error. Clears internal state only on full success.
        - Async commit: runs saves and deletes concurrently via asyncio.gather. Logs each failure with exc_info. Raises the first real Exception, and lets BaseException (e.g., CancelledError) bubble. Attempts deletes even if a save fails. Clears state only on full success.
        - Rollback (sync/async): deletes only files saved during the current transaction. Ignores FileNotFoundError. Logs and re-raises other errors. Clears state after processing.
        - Tracking: records successful saves in _saved_in_transaction for targeted rollback cleanup; state is retained on error to allow inspection/retry.

    .. change:: add `sort_order` to mixin columns for consistent table layout
        :type: feature
        :pr: 581

        - Add sort_order=-100 to primary key columns (id) across all mixins
        - Add sort_order=3001 to sentinel column
        - Add sort_order=3002 to created_at audit column
        - Add sort_order=3003 to updated_at audit column

        This ensures consistent column ordering in generated tables:
        primary keys first, user columns in middle, audit/sentinel columns last.

    .. change:: use `property` in `SQLAlchemyDTO` with `MappedAsDataclass`
        :type: feature
        :pr: 447

        Allow better compatibility with `MappedAsDataclass` and the `SQLALchemyDTO`

    .. change:: add support for SQLAlchemy func expressions in filter classes
        :type: feature
        :pr: 585
        :issue: 519

        Adds support for SQLAlchemy func() expressions in filter classes to eliminate type checker errors when using database functions like `func.random()` or `func.lower()`

        - Updated `OrderBy`, `BeforeAfter`, `OnBeforeAfter`, `CollectionFilter`, `NotInCollectionFilter`, `ComparisonFilter`
        - Enhanced `_get_instrumented_attr()` to handle new types
        - Mock repositories extract field names from `InstrumentedAttribute`, raise helpful error for func expressions (can't execute SQL in-memory)
        - Added integration tests for func expressions

        Note: Different databases use different function names (PostgreSQL: `func.random()`, MySQL: `func.rand()`, SQL Server: `func.newid()`)


.. changelog:: 1.7.0
    :date: 2025-10-13

    .. change:: handle and compare `numpy` arrays
        :type: feature
        :pr: 550

        Direct equality comparisons (`!=`) with numpy arrays in repository update methods raised `ValueError: The truth value of an array with more than one element is ambiguous`

        Adds a safe comparison utility that handle numpy arrays gracefully

    .. change:: enhance visibility of syntax blocks in docs
        :type: feature
        :pr: 570

        Migrates custom documentation styling from hardcoded colors to Shibuya theme's native CSS variable system. This ensures consistent theming across light/dark modes and leverages the configured `accent_color: "amber"` setting.

    .. change:: align CLI commands with complete Alembic API
        :type: feature
        :pr: 569
        :issue: 566, 568

        Implements complete API parity with Alembic 1.16.5 CLI by adding 9 missing commands and completing the stamp command with all options.

    .. change:: lazy attributes getting accessed on repository update method
        :type: bugfix
        :pr: 553
        :issue: 552

        This fixes `Still errors in SQLAlchemyRepository update method with lazy` by moving the guard condition up.

    .. change:: prevent update() from overwriting unset fields with None (#560)
        :type: bugfix
        :pr: 563
        :issue: 560

        Added `was_attribute_set()` helper function that uses SQLAlchemy's
        instance state inspection to check which attributes were actually
        modified/set on the input instance. The update() method now only copies
        attributes that have been explicitly set by the user.

    .. change:: updated_at not being updated
        :type: bugfix
        :pr: 551

        `updated_at` was not correctly updated on some base models.

    .. change:: ensure to_model called with update operation for all data types
        :type: bugfix
        :pr: 575
        :issue: 555

        This PR fixes a bug in the Service layer's `update()` method where dict, Pydantic, msgspec, and attrs data bypassed the `to_model()` operation map, preventing custom `to_model()` implementations from being invoked during update operations.

    .. change:: handle deleted objects gracefully in auto_expunge
        :type: bugfix
        :pr: 574
        :issue: 514

        Resolves InvalidRequestError when deleting objects with `auto_expunge=True` and `auto_commit=True` enabled.

    .. change:: punctuation symbols not visible in dark mode syntax highlighting
        :type: bugfix
        :pr: 576

        Add explicit color styling for `.highlight .p` (punctuation tokens) in both light and dark modes using Shibuya theme's `--gray-12` variable. This ensures brackets, parentheses, commas, and other punctuation symbols are properly visible when viewing code examples in dark mode.

    .. change:: correct closure variable capture in filter provider loops
        :type: bugfix
        :pr: 573
        :issue: 507

        Fixes a closure bug where multiple fields in `in_fields` and `not_in_fields` arrays resulted in only the last field working correctly. This was caused by loop variables being captured by reference rather than by value in nested function definitions.

    .. change:: agent workflow and knowledge repository
        :type: misc
        :pr: 567

        Introduce a structured agent workflow and comprehensive development guides for the AI agent based development. This includes detailed instructions for agents, directory structures for requirements, and updates to existing documentation.


.. changelog:: 1.6.3
    :date: 2025-09-19

    .. change:: additional update and update_many corrections.
        :type: bugfix
        :pr: 537
        :issue: 464, 535

        Updates `update` and `update_many` to properly handle relationships and returning support.

    .. change:: TypeError when initializing SQLAlchemyAsyncQueryRepository
        :type: bugfix
        :pr: 538
        :issue: 534

        Corrects a TypeError reported from the init method of `SQLAlchemyAsyncQueryRepository`

    .. change:: property correction
        :type: bugfix
        :pr: 539

        Property correction for updates

    .. change:: improve `sync_tools` thread handling and update dependencies
        :type: bugfix
        :pr: 545

        Enhance thread management in `sync_tools` to improve performance and reliability.


.. changelog:: 1.6.2
    :date: 2025-08-29

    .. change:: enable loading config from working directory
        :type: feature
        :pr: 527
        :issue: 491

        Correctly allow loading configuration from the current directory

    .. change:: correctly handle lazy attributes on update
        :type: bugfix
        :pr: 533

        Correctly handle `viewownly` and `lazy` loaded relationships during update.

    .. change:: prevent AttributeError when schema_dump receives None values
        :type: bugfix
        :pr: 530

        - `advanced_alchemy/service/typing.py`: Fixed `has_dict_attribute()` function
        - `tests/unit/test_attrs_integration.py`: Added test case for `None` value handling

    .. change:: add warning message when using fallback value for a primary key
        :type: bugfix
        :pr: 529

        - Add warning message when using `uuid` instead of `nanoid`
        - Add warning message when using `uuid4` instead of `uuid6` or `uuid7`

    .. change:: litestar fileobject example
        :type: bugfix
        :pr: 531

        Fix litestar fileobject example

    .. change:: pass Content-Type and metadata to backend storage
        :type: bugfix
        :pr: 528

        - Modified `save_object` and `save_object_async` methods to collect attributes from `FileObject`
        - Pass `content_type` as `"Content-Type"` in the `attributes` parameter
        - Include any custom metadata from `FileObject.metadata`
        - Added proper typing for the attributes dictionary


.. changelog:: 1.6.1
    :date: 2025-08-26

    .. change:: `to_schema` and `attrs` type hint correction
        :type: bugfix
        :pr: 516

        Corrects an issue where the type hint was incorrect when `attrs` or `cattrs` were not installed.

    .. change:: suppress `passlib` caused pytest warnings and other session warnings
        :type: bugfix
        :pr: 518

        Suppress warnings caused by `passlib` during testing.

    .. change:: `IdentityPrimaryKey` correctly generates an `IDENTITY` DDL
        :type: bugfix
        :pr: 523

        Ensure that the `IdentityPrimaryKey` correctly generates `IDENTITY` DDL across multiple database dialects, including PostgreSQL, Oracle, and SQL Server. Update dependencies and add tests to verify the functionality.


.. changelog:: 1.6.0
    :date: 2025-08-18

    .. change:: server side session backend
        :type: feature
        :pr: 429

        Implements a server side session backend using SQLAlchemy. Works with an Async or Sync configuration.

    .. change:: handle relationship data in model_from_dict for service.create()
        :type: bugfix
        :pr: 512

        Fixed regression where service.create() method stopped handling relationship data correctly when passed SQLAlchemy model instances. Changed model_from_dict() in _util.py to use `__mapper__.attrs.keys()` instead of `__mapper__.columns.keys()` to include relationship attributes alongside column attributes.
         - Use `attrs.keys()` to include both columns and relationships
         - Add comprehensive tests for relationship handling in model_from_dict
         - Verify unknown attributes are still ignored


.. changelog:: 1.5.0
    :date: 2025-08-13

    .. change:: correct typing issue in `litestar` example
        :type: bugfix
        :pr: 498

        Fixed typing issue in `Litestar` usage documentation

    .. change:: correctly handle `id_attribute` with `update`
        :type: bugfix
        :pr: 502

        Correctly merge attributes onto existing instance when using `id_attribute` and `update`

    .. change:: gzip and zipped fixture support
        :type: feature
        :pr: 500

        Contains support for automatically extracting and loading data from zipped fixture files

    .. change:: match against complex types
        :type: feature
        :pr: 501

        Correctly handle complex data types for matching fields

    .. change:: `attrs` integration
        :type: feature
        :pr: 503

        Adds `attrs` support into the `ResultConverter` mixin.  This enables `to_schema` and `schema_dump` to natively understand `attrs`.


.. changelog:: 1.4.5
    :date: 2025-06-28

    .. change:: add the DefaultBase class to __all__
        :type: feature
        :pr: 482
        :issue: 481

        Adds [`DefaultBase`](https://github.com/litestar-org/advanced-alchemy/blob/6cc26ef8d53bc04f89a070337f8b0ab07a1bac46/advanced_alchemy/base.py#L517) class to `__all__` to match other public classes in the module.

    .. change:: Update list and count
        :type: bugfix
        :pr: 487

        Minor adjustment to the list and count method


.. changelog:: 1.4.4
    :date: 2025-05-26

    .. change:: support for alembic 1.16 `toml_file` configuration
        :type: bugfix
        :pr: 479

        Updates the AlembicCommand to use named arguments and support Alembic 1.16's new `toml_file` parameter.


.. changelog:: 1.4.3
    :date: 2025-05-12

    .. change:: add __all__ exports for password hashing backends
        :type: feature
        :pr: 471

        This update adds __all__ exports for the Argon2, Passlib, and Pwdlib hashing backends, improving module visibility and usability.

    .. change:: Add identity Mixin for Primary Keys
        :type: feature
        :pr: 473
        :issue: 441

        The sequences based BigInt key offers the most compatibility, but many would prefer to use the Identity column when the database supports it.

        This changes implements a basic Identity primary key mixin

    .. change:: `wrap_exceptions` is re-enabled
        :type: bugfix
        :pr: 475
        :issue: 472

        `wrap_exceptions` is now correctly passed into the exception handler context manager.


.. changelog:: 1.4.2
    :date: 2025-05-04

    .. change:: correct type hints for with_for_update to ForUpdateParameter
        :type: bugfix
        :pr: 465

        This change fixes the type hint for the `with_for_update` parameter in the repositories.

    .. change:: BigIntPrimaryKey does not respect schema names
        :type: bugfix
        :pr: 469
        :issue: 466

        BigIntPrimaryKey will now respect schema names.


.. changelog:: 1.4.1
    :date: 2025-04-28

    .. change:: raise if filter operator is not in `operators_map`
        :type: bugfix
        :pr: 463
        :issue: 453

        Raise exception if filter operator does not exist in operators_map

    .. change:: `uniquify` respects init method override
        :type: bugfix
        :pr: 462

        Passing `uniquify` as an `__init__` argument now works as expected.


.. changelog:: 1.4.0
    :date: 2025-04-27

    .. change:: PasswordHash field type
        :type: feature
        :pr: 452

        Implements a PasswordHash field type with multiple supported backends.

        Includes built-in backends for:
        - `passlib`
        - `argon2`
        - `pwdlib`


.. changelog:: 1.3.2
    :date: 2025-04-25

    .. change:: remove stringified type hint
        :type: bugfix
        :pr: 457

        "De-stringifies" the Filter type hints to prevent runtime type resolutions in some cases

    .. change:: FileObject native Pydantic Core integration
        :type: bugfix
        :pr: 458

        File object will now serialize properly in pydantic.

        More complete FastAPI examples added.


.. changelog:: 1.3.1
    :date: 2025-04-21

    .. change:: updated example `litestar_service.py` model
        :type: bugfix
        :pr: 450
        :issue: 449

        Updates the ``litestar_service.py`` example models to correctly handle
        relationship updates for ``AuthorModel`` and ``BookModel``.

    .. change:: `create_service_provider` supports any configuration now
        :type: bugfix
        :pr: 451

        The Litestar service provider now allows a user to specify the specific dependency key to use for the session.  Previously the factory only worked with the `db_session` key.

    .. change:: update service provider to use dynamic session dependency key
        :type: bugfix
        :pr: 454

        Update the Litestar service provider to use dynamic session dependency key

    .. change:: allows positional args for session
        :type: feature
        :pr: 455

        This change allows for arguments to also be matched when generating a service provider closure.


.. changelog:: 1.3.0
    :date: 2025-04-18

    .. change:: btn ui
        :type: bugfix
        :pr: 446

        Corrects the button UI in the documentation under certain viewport sizes.

    .. change:: add dependency provider
        :type: feature
        :pr: 431

        Add dependency factories for filters.


.. changelog:: 1.2.0
    :date: 2025-04-15

    .. change:: migration generation produces duplicated unique constraints
        :type: bugfix
        :pr: 434
        :issue: 427

        Removes column re-ordering component was incorrectly causing incorrect constraints to be genreated.

    .. change:: make `SentinelMixin` compatible with `MappedAsDataclass`
        :type: bugfix
        :pr: 442

        `MappedAsDataclass` is a mixin introduced in SQLAlchemy 2.0. It introduces massive DX improvements to SQLAlchemy by introducing dataclass type validation to SQLAlchemy models. However, this mixin is incompatible with SQLAlchemy's recommended method of implementing a sentinel column as written in their [documentation](https://docs.sqlalchemy.org/en/20/core/connections.html#configuring-sentinel-columns).

        This PR fixes this incompatibility as suggested by the SQLAlchemy maintainer in this [discussion](https://github.com/sqlalchemy/sqlalchemy/discussions/12519#discussioncomment-12804658).

    .. change:: enable standard order by
        :type: feature
        :pr: 438

        Enables the standard `UnaryOperator` order by support in addition to the existing `OrderingPair`

    .. change:: additional filter configuration options
        :type: feature
        :pr: 444

        Implements the following filters as configurable options:
        - NotInCollection
        - Collection

        Search now also accepts a set of strings in addition to a comma delimmited list.


.. changelog:: 1.1.1
    :date: 2025-04-07

    .. change:: fsspec is not installed
        :type: bugfix
        :pr: 432

        Corrects an import issue when `fsspec` and `obstore` are both missing.


.. changelog:: 1.1.0
    :date: 2025-04-06

    .. change:: add stamp command
        :type: feature
        :pr: 428

        Adds the Alembic `stamp` command to the CLI that will stamp the current database state into the migrations directory.

    .. change:: adds an `ExistsFilter` and `NotExists` filter
        :type: feature
        :pr: 336
        :issue: 331

        Implements new `Exists` and `NotExists` filters to more easily apply this type of logic to queries.

    .. change:: fully migrate to `pytest-databases`
        :type: feature
        :pr: 430

        Migrates all database fixtures to `pytest-database`

    .. change:: file object data type
        :type: feature
        :pr: 291
        :issue: 24

        Implement a file data type that leverages `obstore` or `fsspec`.  Supports any supported FSSpec or Obstore backend it including `sftp`, `gcs`, `s3`, `local`, and more.

    .. change:: Implements a `MultiFilter` type for complex searches
        :type: feature
        :pr: 311

        This PR implements a "Multi-Filter" Filter type.

        It allows:
        - Create a collection of filters from an input
        - Allows filters to be groups with and/or logic


.. changelog:: 1.0.2
    :date: 2025-04-01

    .. change:: prevent forward resolution issues
        :type: bugfix
        :pr: 423

        Removes some stringified representations to help with the forward resolution of `datetime` and `Collection`.

    .. change:: correctly set `uniquify` from `new`
        :type: bugfix
        :pr: 424

        Unquify is now correctly set when passed into the `new`/`init` methods.

        Introduced tests for `sync_tools` utilities, including `maybe_async_`, `maybe_async_context`, `SoonValue`, `TaskGroup`, and others.

        Improves coverage for async and sync function handling, context managers, and value management.

    .. change:: remove accidental litestar import
        :type: bugfix
        :pr: 426

        Remove an incorrect import of `console` from `litestar.cli._utils` and replace it with a correct import from `rich`. This change ensures proper functionality without unnecessary dependencies.


.. changelog:: 1.0.1
    :date: 2025-03-19

    .. change:: properly serialize `Relationship` type hints
        :type: bugfix
        :pr: 422

        Adds `sqlalchemy.orm.Relationship` to the supported type hints for the `SQLAlchemyDTO`


.. changelog:: 1.0.0
    :date: 2025-03-18

    .. change:: remove deprecated packages removed in `v1.0.0`
        :type: misc
        :pr: 419

        Removes deprecated packages and prepares for 1.0 release.

    .. change:: logic correction for window function
        :type: bugfix
        :pr: 421

        Corrects the logic for using a count with a window function.


.. changelog:: 0.34.0
    :date: 2025-03-10

    .. change:: allow custom `not_found` error messages
        :type: feature
        :pr: 417
        :issue: 391

        Enhance the SQLAlchemy exception wrapper to handle NotFoundError with custom error messages and improved error handling. This includes:

        - Adding a 'not_found' key to ErrorMessages type
        - Extending wrap_sqlalchemy_exception to catch and handle NotFoundError
        - Updating default error message templates with a not_found message
        - Adding unit tests for custom NotFoundError handling

    .. change:: Refactor Sanic extension for multi-config support
        :type: feature
        :pr: 415
        :issue: 375

        This commit refactors the Sanic extension for Advanced Alchemy:

        - Refactored configuration handling with support for multiple database configurations
        - Added methods for retrieving async and sync sessions, engines, and configs
        - Improved dependency injection with new provider methods
        - Simplified extension initialization and registration
        - Updated example and test files to reflect new extension structure
        - Removed deprecated methods and simplified the extension interface


.. changelog:: 0.33.2
    :date: 2025-03-09

    .. change:: simplify session type hints in service providers
        :type: bugfix
        :pr: 414

        Remove unnecessary scoped session type hints from service provider functions.

        Prevents the following exception from being incorrectly raised:

        `TypeError: Type unions may not contain more than one custom type - type typing.Union[sqlalchemy.ext.asyncio.session.AsyncSession, sqlalchemy.ext.asyncio.scoping.async_scoped_session[sqlalchemy.ext.asyncio.session.AsyncSession], NoneType] is not supported.`


.. changelog:: 0.33.1
    :date: 2025-03-07

    .. change:: add session to namespace signature
        :type: feature
        :pr: 412

        The new filter providers expect that the sessions are in the signature namespace.  This ensures there are no issues when configuring the plugin.


.. changelog:: 0.33.0
    :date: 2025-03-07

    .. change:: Add dependency factory utilities
        :type: feature
        :pr: 405

        Introduces a new module `advanced_alchemy.extensions.litestar.providers` with comprehensive dependency injection utilities for SQLAlchemy services in Litestar. The module provides:

        - Dynamic filter configuration generation
        - Dependency caching mechanism
        - Flexible filter and pagination support
        - Singleton metaclass for dependency management
        - Configurable filter and search dependencies


.. changelog:: 0.32.2
    :date: 2025-02-26

    .. change:: Litestar extension: Use ``SerializationPlugin`` instead of ``SerializationPluginProtocol``
        :type: misc
        :pr: 401

        Use ``SerializationPlugin`` instead of ``SerializationPluginProtocol``


.. changelog:: 0.32.1
    :date: 2025-02-26

    .. change:: Litestar extension: Use ``CLIPlugin`` instead of ``CLIPluginProtocol``
        :type: misc
        :pr: 399

        Internal change migrating from using Litestar's ``CLIPluginProtocol`` to
        ``CLIPlugin``.


.. changelog:: 0.32.0
    :date: 2025-02-23

    .. change:: remove `limit` and `offset` from count statement
        :type: bugfix
        :pr: 395

        Remove `limit` and `offset` from count statement

    .. change:: rename `force_basic_query_mode`
        :type: misc
        :pr: 396

        Renames `force_basic_query_mode` to `count_with_window_function`.  This is also exposed as a class/init parameter for the service and repository.

    .. change:: add Enum to default type decoders
        :type: feature
        :pr: 397

        Extends the default `msgspec` type decoders to handle Enum types by converting them to their underlying value during serialization


.. changelog:: 0.31.0
    :date: 2025-02-18

    .. change:: Fix reference in `changelog.py`
        :type: bugfix
        :pr: 383

        Should link to the AA repo, not litestar :)

    .. change:: Query repository list method for custom queries
        :type: bugfix
        :pr: 379
        :issue: 338

        Fix query repositories list method according to [documentation](https://advanced-alchemy.litestar.dev/latest/usage/repositories.html#query-repository).

        Now its return a list of tuples with values instead of first column of the query.

    .. change:: remove 3.8 support
        :type: misc
        :pr: 386

        Removes 3.8 support and removes future annotations in a few places for better compatibility

    .. change:: remove future annotations
        :type: feature
        :pr: 387

        This removes the usage of future annotations.

    .. change:: add `uniquify` to service and repo
        :type: feature
        :pr: 389

        Exposes the `uniquify` flag in all functions on the repository and add to the service

    .. change:: improved default serializer
        :type: feature
        :pr: 390

        Improves the default serializer so that it handles various types a bit better


.. changelog:: 0.30.3
    :date: 2025-01-26

    .. change:: add `wrap_exceptions` option to exception handler.
        :type: feature
        :pr: 363
        :issue: 356

        When `wrap_exceptions` is `False`, the original SQLAlchemy error message will be raised instead of the wrapped Repository error
        (Bug: `wrap_sqlalchemy_exception` masks db errors)

    .. change:: simplify configuration hash
        :type: feature
        :pr: 366

        The hashing method on the SQLAlchemy configs can be simplified.  This should be enough to define a unique configuration.

    .. change:: use `lifespan` context manager in Starlette and FastAPI
        :type: bugfix
        :pr: 368
        :issue: 367

        Modifies the Starlette and FastAPI integrations to use the `lifespan` context manager instead of the `startup`\`shutdown` hooks.  If the application already has a lifespan set, it is wrapped so that both execute.


.. changelog:: 0.30.2
    :date: 2025-01-21

    .. change:: add hash to config classes
        :type: feature
        :pr: 358
        :issue: 357

        Adds hash function to `SQLAlchemySyncConfig` and `SQLAlchemyAsyncConfig` classes.


.. changelog:: 0.30.1
    :date: 2025-01-20

    .. change:: Using init db CLI command creates migrations directory in unexpected place
        :type: bugfix
        :pr: 354
        :issue: 351

        When initializing migrations with the CLI, if no directory is specified, the directory from the configuration will be used.


.. changelog:: 0.30.0
    :date: 2025-01-19

    .. change:: standardize on `autocommit_include_redirect`
        :type: bugfix
        :pr: 349

        The flask plugin incorrectly used the term `autocommit_with_redirect` instead of the existing `autocommit_include_redirect`.

        This changes makes the name consistent before we bump to a `1.x` release

    .. change:: implement default schema serializer
        :type: bugfix
        :pr: 350

        This corrects an issue that caused the Flask extension to use the incorrect serializer for encoding JSON

    .. change:: refactored integration with CLI support
        :type: feature
        :pr: 352

        Refactored the Starlette and FastAPI integration to support multiple configurations and sessions.  Additionally, FastAPI will now have the database commands automatically registered with the FastAPI CLI.

    .. change:: reorganize Sanic extension
        :type: feature
        :pr: 353

        The Sanic integration now aligns with the structure and idioms used in the other integrations.


.. changelog:: 0.29.1
    :date: 2025-01-17

    .. change:: add convenience hooks for `to_model` operations
        :type: feature
        :pr: 347

        The service layer has always has a `to_model` function that accepts data and optionally an operation name.  It would return a SQLAlchemy model no matter the input you gave it.

        It is possible to move business logic into this `to_model` layer for populating fields on insert.  (i.e. slug fields or tags, etc.).

        When having logic for `insert`, `update`, `delete`, and `upsert`, that function can be a bit overwhelcoming.  Now, there are helper functions that you can use that is specific to each DML hook:

        * `to_model_on_create`
        * `to_model_on_update`
        * `to_model_on_delete`
        * `to_model_on_upsert`


.. changelog:: 0.29.0
    :date: 2025-01-17

    .. change:: fully qualify all `datetime` module references
        :type: bugfix
        :pr: 341

        All date time references are now full qualified to prevent any forward resolution issues with

        `from datetime import datetime`

        and

        `import datetime`

    .. change:: disabled `timezone` in alembic.ini
        :type: bugfix
        :pr: 344

        Disabled `timezone` in alembic.ini to fix `alembic.util.exc.CommandError: Can't locate timezone: UTC` error while applying migrations

        Reference:
        https://alembic.sqlalchemy.org/en/latest/tutorial.html#editing-the-ini-file

    .. change:: various typing improvements for services
        :type: feature
        :pr: 342
        :issue: 261

        Improved typing in the service layer and adds a additional type guards.

    .. change:: Auto extend Flask CLI and add session integration
        :type: feature
        :pr: 111

        The Advanced Alchemy alembic CLI is now auto-extended to your Flask application.

        The Flask extension now also has a session handling middleware for handling auto-commits.

        Last, but not least, there's an experimental async portal that integrates a long running asyncio loop for running async operations in Flask.  Using `foo = portal.call(<async function>)` you can get the result of an asynchronous function from a sync context.


.. changelog:: 0.28.0
    :date: 2025-01-13

    .. change:: add `bind-key` option to CLI
        :type: feature
        :pr: 339

        Adds a `bind-key` option to the Advance Alchemy CLI groups.

        When present, the Alembic configs will be injected with the corresponding key.


.. changelog:: 0.27.1
    :date: 2025-01-11

    .. change:: correction for `3.8` and `3.9` type hints
        :type: bugfix
        :pr: 330

        Makes a few corrections to type hints in examples and tests to ensure 3.8 and 3.9 support


.. changelog:: 0.27.0
    :date: 2025-01-11

    .. change:: add `error_messages` as class level configuration
        :type: feature
        :pr: 315

        Exposes ``error_messages`` as a class level configuration in the repository and service classes.

    .. change:: implement reusable CLI
        :type: feature
        :pr: 320

        Exposes a reusable CLI for creating and updating releases.  This can be used to extend any existing Click or Typer CLI.

    .. change:: adds additional type guard helpers
        :type: feature
        :pr: 322

        Addition typing utilities to help with type checking and validation.


.. changelog:: 0.26.0
    :date: 2025-01-11

    .. change:: `AsyncAttrs` & remove `noload` default
        :type: feature
        :pr: 305

        This PR adds the `AsyncAttrs` to the default declarative bases for convenience.

        It also changes the `inherit_lazy_relationships == False` behavior to use `lazyload`.  SQLAlchemy will be deprecating `noload` in version 2.1

    .. change:: `litestar` DTO enhancements
        :type: feature
        :pr: 310
        :issue: 306

        The Litestar DTO has been enhanced with:
        - The SQLAlchemyDTOConfig's `exclude`, `include`, and `rename_fields` fields will now accept string or `InstrumentedAttributes`
        - DTO supports `WriteOnlyMapped` and `DynamicMapped`

    .. change:: add default exception handler for `litestar` integration
        :type: feature
        :pr: 308
        :issue: 275

        This adds a configuration option to automatically enable an exception handler for Repository errors.

        This will update the exception handler if you do not have one already configured for the RepositoryException class


.. changelog:: 0.25.0
    :date: 2025-01-11

    .. change:: add max length for encrypted string
        :type: feature
        :pr: 290

        The EncryptedString field now has the ability to validate against a set length.


    .. change:: `AsyncAttrs` & remove `noload` default
        :type: feature
        :pr: 305

        This PR adds the `AsyncAttrs` to the default declarative bases for convenience.

        It also changes the `inherit_lazy_relationships == False` behavior to use `lazyload`.  SQLAlchemy will be deprecating `noload` in version 2.1


.. changelog:: 0.24.0
    :date: 2025-01-11

    .. change:: remove lambda statement usage
        :type: feature
        :pr: 288
        :issue: 286, 287

        Removes the use of lambda statements in the repository and service classes.  This has no change on the end user API, however, it should remove strange queries errors seen.


.. changelog:: 0.23.0
    :date: 2025-01-11

    .. change:: regression caused by conditional import Sequence for pagination.py
        :type: bugfix
        :pr: 274
        :issue: 272

        Import Sequence directly from collections.abc
        Remove conditional import using TYPE_CHECKING
        Add noqa comment to suppress potential linter warnings

    .. change:: make sure `anyio` is optional
        :type: bugfix
        :pr: 278

        When running standalone or with a synchronous web framework, `anyio` is not required.  This PR ensures that there are no module loading failures due to the missing import.

    .. change:: Improved typing of `ModelDictT`
        :type: feature
        :pr: 277

        Fixes typing issues in service


        https://github.com/litestar-org/advanced-alchemy/issues/265

        This still doesn't solve the problem of UnknownVariableType if the subtypes of ModelDictT are not installed (eg: Pydantic)
        But at least it solves the problem of incompatibilities when they are installed


.. changelog:: 0.22.0
    :date: 2025-01-11

    .. change:: CLI argument adjustment
        :type: bugfix
        :pr: 270

        Changes the argument name so that it matches the name given in `click.option`.


.. changelog:: 0.21.0
    :date: 2025-01-11

    .. change:: bind session to session class instead of to the session maker
        :type: bugfix
        :pr: 268
        :issue: 267

        binds session into sanic extension as expected

        in the original code, session maker was defined and then the dependency for session overwrites it with a session maker as the type.  this seems non-ideal -- you can't get the session maker and when you ask for the session maker you get a session object

        instead, this looks at the sessionmaker `class_` property for adding the sanic dependency

    .. change:: correct regex mappings for duplicate and foreign key errors
        :type: bugfix
        :pr: 266
        :issue: 262

        Swap the variable names for DUPLICATE_KEY_REGEXES and FOREIGN_KEY_REGEXES to correctly match their contents.
        This ensures that the error detection for duplicate keys and foreign key violations works as intended across different database backends.

    .. change:: Dump all tables as JSON
        :type: feature
        :pr: 259

        Adds a new CLI command to export tables to JSON.  Similar to a Django dumpdata command.


.. changelog:: <=0.20.0
    :date: 2025-01-11

    .. change:: CollectionFilter returns all entries if values is empty
        :type: bugfix
        :pr: 52
        :issue: 51

        Bug: CollectionFilter returns all entries if values is empty

        a simple `1=-1` is appended into the `where` clause when an empty list is passed into the `in` statement.

    .. change:: better handle empty collection filters
        :type: bugfix
        :pr: 62

        Currently, [this](https://github.com/cofin/litestar-fullstack/blob/main/src/app/lib/dependencies.py#L169) is how you can inject these filters in your app.

        When using the `id_filter` dependency on it's own, you have to have an additional not-null check before passing it into the repository.

        This change handles that and allows you to pass in all filters into the repository function without checking their nullability.

    .. change:: service `exists` should use `exists` from repository
        :type: bugfix
        :pr: 68

        The service should use the repository's implementation of `exists` instead of a new one with a `count`.

    .. change:: do not set `id` with `item_id` when `None`
        :type: bugfix
        :pr: 67

        This PR prevents the primary key from being overrwitten with `None` when using the service without the `item_id` parameter.

    .. change:: sqlalchemy dto for models non `Column` fields
        :type: bugfix
        :pr: 75

        Examples of such fields are `ColumnClause` and `Label`, these are generated when using `sqlalchemy.func`

        - Fix SQLAlchemy dto generation for litestar when using models that have fields that are not instances of `Column`. Such fields arise from using expressions such as `func`.

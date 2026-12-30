=====================
CLI Command Workflows
=====================

Once :doc:`your config is connected </usage/cli>`, day-to-day schema changes follow the same commands whether you run ``alchemy ...``, ``litestar database ...``, or ``flask database ...``.

Everyday Migration Flow
-----------------------

1. **Set up migrations once** in a new project, generate a migration script from your models, and apply it:

   .. code-block:: bash

       alchemy init migrations
       alchemy make-migrations -m "create blog tables"
       alchemy upgrade head

2. **Undo the last migration** or **preview raw SQL** without touching the database:

   .. code-block:: bash

       alchemy downgrade -1
       alchemy upgrade head --sql

.. note:: **PostgreSQL enum changes**

   Alembic's autogenerate does not detect changes to PostgreSQL native ``ENUM`` types on its own (such as adding a value to an existing ``StrEnum``). Advanced Alchemy automatically enables this detection for PostgreSQL connections when `alembic-postgresql-enum <https://pypi.org/project/alembic-postgresql-enum/>`_ is installed (included automatically with the ``asyncpg``, ``psycopg``, and ``psycopg2`` extras):

   .. tab-set::
       :sync-group: pkg

       .. tab-item:: uv
           :sync: uv

           .. code-block:: bash

               uv add "advanced-alchemy[asyncpg]"

       .. tab-item:: pip
           :sync: pip

           .. code-block:: bash

               pip install "advanced-alchemy[asyncpg]"

       .. tab-item:: pdm
           :sync: pdm

           .. code-block:: bash

               pdm add "advanced-alchemy[asyncpg]"

       .. tab-item:: poetry
           :sync: poetry

           .. code-block:: bash

               poetry add "advanced-alchemy[asyncpg]"

   Both :class:`~advanced_alchemy.alembic.commands.AlembicCommandConfig` and the generated ``env.py`` load ``alembic_postgresql_enum`` inside ``contextlib.suppress(ModuleNotFoundError)`` when the target dialect is PostgreSQL, so no manual configuration is required.

.. note:: **Programmatic migrations and engine lifecycle**

   When invoking :class:`~advanced_alchemy.alembic.commands.AlembicCommands` programmatically, the generated ``sync`` and ``asyncio`` ``env.py`` templates reuse the engine supplied via ``config.engine`` without calling ``dispose()`` on it (preserving in-memory SQLite databases and caller-owned connection pools). For pooled async engines executed under ``asyncio.run()``, the template detaches the migration connection in a ``finally`` block so it closes cleanly inside the transient event loop without returning a closed-loop connection to the pool.

   Use :meth:`~advanced_alchemy.alembic.commands.AlembicCommands.use_connection` to share an active connection or run migrations inside an already-running asyncio event loop (``with alembic_commands.use_connection(conn) as cmds:`` or ``async with alembic_commands.use_connection() as cmds:``). It bridges async commands through ``connection.run_sync(...)`` and restores or clears ``config.attributes["connection"]`` on exit, including on exceptions. Omitting ``connection`` opens one with ``engine.connect()`` and commits on clean exit only if a transaction remains open; pass a connection from ``engine.begin()`` when multiple commands must share one atomic transaction, and create a separate :class:`~advanced_alchemy.alembic.commands.AlembicCommands` instance per concurrent task or thread. Existing projects initialized with older templates should update ``migrations/env.py`` to check ``config.attributes.get("connection")`` when using shared connections.

.. note:: **Transactional migrations and autocommit blocks**

   Generated migration scripts run inside Alembic's transaction context so schema changes roll back atomically on databases that support transactional DDL (such as PostgreSQL and SQL Server), and data changes in ``data_upgrades()`` / ``data_downgrades()`` roll back on failure across transactional backends.

   When a specific statement cannot run inside a transaction block (for example, PostgreSQL ``CREATE INDEX CONCURRENTLY`` or ``DROP INDEX CONCURRENTLY``), wrap only that statement locally with ``with op.get_context().autocommit_block():`` inside the revision file. Projects initialized with older versions of Advanced Alchemy can remove the top-level ``with op.get_context().autocommit_block():`` wrapper from ``migrations/script.py.mako`` to enable transactional rollback for newly generated revisions.

Checking Configs and Schema Drift in CI
---------------------------------------

Run ``show-config`` to confirm which databases were found, and run ``check`` in CI to catch model changes that are missing a migration file:

.. code-block:: bash

    alchemy show-config
    alchemy check
    alchemy history --indicate-current

Handling Parallel Git Branches
------------------------------

When two teammates create migrations on separate branches, merge both heads into one linear revision before deploying:

.. code-block:: bash

    alchemy heads --verbose
    alchemy merge heads -m "merge feature migrations"

Adopting an Existing Database or Exporting Data
-----------------------------------------------

.. tab-set::

    .. tab-item:: Mark Existing Schema Current

        .. code-block:: bash

            alchemy ensure-version
            alchemy stamp head

    .. tab-item:: Export Seed Files

        .. code-block:: bash

            alchemy dump-data --table "*" --dir ./fixtures

    .. tab-item:: Reset Local Dev Tables

        .. code-block:: bash

            alchemy drop-all --no-prompt

.. warning::

    ``drop-all`` permanently deletes every mapped table in the target database. Only run it against disposable local or test databases.

Exporting Large Tables as Sharded Fixtures
------------------------------------------

``dump-data`` writes one ``<table>.json`` file per table by default. Four options change the output:

.. list-table::
   :header-rows: 1
   :widths: 32 68

   * - Option
     - Effect
   * - ``--format [json|jsonl|csv]``
     - File format. Defaults to ``json``.
   * - ``--compression [none|gzip|zip]``
     - Compression. Defaults to ``none``.
   * - ``--max-file-size SIZE``
     - Starts a new shard before a file would grow past this size on disk. Accepts bytes or a number with a ``K``, ``M``, or ``G`` suffix in 1024 units, optionally followed by ``B`` or ``iB`` (for example ``50M``, ``50MiB``, or ``1g``).
   * - ``--max-records INTEGER``
     - Starts a new shard after this many rows. Must be at least 1.

Rows are streamed from the database in batches, so a large table never has to fit in memory. This command writes every table as gzip-compressed JSON Lines shards of at most 50 MiB each, named ``<table>.001.jsonl.gz``, ``<table>.002.jsonl.gz``, and so on:

.. code-block:: bash

    alchemy dump-data --table "*" --dir ./fixtures --format jsonl --compression gzip --max-file-size 50M

Running the command again replaces every existing file for each exported table, including leftover shards from an earlier run. Load the files back with the helpers in :doc:`database_seeding`.

Interactive Database Shell
--------------------------

Launch a Python REPL pre-loaded with your database helpers and mapped models:

.. code-block:: bash

    alchemy shell
    alchemy shell --bind-key analytics
    alchemy shell --import myapp.models
    alchemy shell --plain

``IPython`` is optional and used automatically when installed; without it, ``alchemy shell`` falls back to :class:`code.InteractiveConsole` and displays a banner tip pointing to ``advanced-alchemy[shell]`` (unless ``--plain`` is passed). Install the ``shell`` extra to include ``IPython`` alongside the CLI dependencies:

.. tab-set::
    :sync-group: pkg

    .. tab-item:: uv
        :sync: uv

        .. code-block:: bash

            uv add "advanced-alchemy[shell]"

    .. tab-item:: pip
        :sync: pip

        .. code-block:: bash

            pip install "advanced-alchemy[shell]"

    .. tab-item:: pdm
        :sync: pdm

        .. code-block:: bash

            pdm add "advanced-alchemy[shell]"

    .. tab-item:: poetry
        :sync: poetry

        .. code-block:: bash

            poetry add "advanced-alchemy[shell]"

The shell namespace exposes ``config``, ``engine``, ``session_maker``, ``get_session``, ``select``, and every mapped model whose table belongs to the selected configuration's metadata (plus ``run(coro)`` on a persistent event loop for async configs). Pass ``--import`` / ``-i`` (repeatable) to import model modules outside your config module. Non-memory async configs use ``NullPool`` and engine pools (including read/write routing pools) are disposed on exit. Inside IPython, async configs support both ``run(coro)`` and native top-level ``await``. For synchronous ``%sql`` / ``%%sql`` magics, ``jupysql`` can be installed separately (sync SQLAlchemy 2.0 engines only).

See :doc:`/reference/cli` for every command flag.

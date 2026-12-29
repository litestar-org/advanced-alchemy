Contribution Guide
==================

Setting up the environment
--------------------------

1. Run ``make install-uv`` to install `uv <https://docs.astral.sh/uv/>`_ if not already installed
1. Run ``make install`` to install all dependencies and pre-commit hooks

Code contributions
------------------

.. important::
   We use a vouching system here, so PRs from outside contributors without an existing vouch are closed automatically.
   Before opening a PR, talk through the problem and your approach on an
   `issue <https://github.com/litestar-org/advanced-alchemy/issues>`_, in
   `GitHub Discussions <https://github.com/litestar-org/advanced-alchemy/discussions>`_, or on
   `Discord <https://discord.gg/litestar>`_. Using AI tools to help write code is fine if you understand the changes,
   explain them yourself, and follow our
   `AI Policy <https://github.com/litestar-org/advanced-alchemy/blob/main/AI_POLICY.md>`_.

Workflow
++++++++

1. `Fork <https://github.com/litestar-org/advanced-alchemy/fork>`_ the `Advanced Alchemy repository <https://github.com/litestar-org/advanced-alchemy>`_
2. Clone your fork locally with git
3. `Set up the environment <#setting-up-the-environment>`_
4. Make your changes
5. Run ``make lint`` to run linters and formatters. This step is optional and runs
   automatically via pre-commit before each commit, or manually to apply formatting fixes.
6. Commit your changes to git
7. Push the changes to your fork
8. Open a `pull request <https://docs.github.com/en/pull-requests>`_ directly on GitHub once vouched (if you opened one
   before being vouched, a maintainer commenting ``!vouch`` on the closed pull request will reopen it automatically).
   Keep "Allow edits by maintainers" enabled on personal forks if you would like maintainers to help with small fixes.
   Give the pull request a descriptive title indicating what it changes. If it has a corresponding open issue, the issue
   number should be included in the title as well. For example a pull request that fixes issue
   ``bug: Increased stack size making it impossible to find needle #100`` could be titled
   ``fix(#100): Make needles easier to find by applying fire to haystack``

.. tip:: Pull requests and commits all need to follow the
    `Conventional Commit format <https://www.conventionalcommits.org>`_

.. note:: Running SQL Server integration tests locally requires the `ODBC Driver for SQL Server <https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server?view=sql-server-ver16>`_ (for example, via `unixODBC <https://www.unixodbc.org/>`_).

Guidelines for writing code
----------------------------

- All code should be fully `typed <https://peps.python.org/pep-0484/>`_. This is enforced via
  `mypy <https://mypy.readthedocs.io/en/stable/>`_ and `Pyright <https://github.com/microsoft/pyright>`_.
- All code should be tested. This is enforced via `pytest <https://docs.pytest.org/en/stable/>`_.
- All code should be properly formatted and linted. This is enforced via `Ruff <https://docs.astral.sh/ruff/>`_.

Writing and running tests
+++++++++++++++++++++++++

Unit tests live under ``tests/unit/`` and multi-database integration tests live under ``tests/integration/``:

.. code-block:: bash

   uv run pytest tests/unit -q   # Run pure-Python unit tests
   make test-fast                # Run unit tests + embedded PostgreSQL integration tests
   make test                     # Run the full multi-database test suite

Project documentation
---------------------

The documentation is located in the ``/docs`` directory and is built with `reStructuredText <https://docutils.sourceforge.io/rst.html>`_ and
`Sphinx <https://www.sphinx-doc.org/en/master/>`_. See the
`reStructuredText primer <https://www.sphinx-doc.org/en/master/usage/restructuredtext/basics.html>`_ and
`Sphinx quickstart <https://www.sphinx-doc.org/en/master/usage/quickstart.html>`_ for syntax details.

Running the docs locally
++++++++++++++++++++++++

To run or build the docs locally, you need to first install the required dependencies:

``make install``

Then you can serve the documentation with ``make docs-serve``, or build them with ``make docs``.

Creating a new release
----------------------

1. **Set up your environment**

   - Ensure you have the ``gh`` CLI installed and logged in to GitHub.
   - Switch to the ``main`` branch.

2. **Install and update dependencies**

   - Run:

     .. code-block:: bash

        make install   # Install all dependencies
        make upgrade   # Update dependencies to the latest versions
        make docs      # Verify documentation builds

3. **Bump the version**

   - Run:

     .. code-block:: bash

        make release bump=patch

   - Use ``bump=minor`` or ``bump=major`` if you need to bump the minor or major version instead.

4. **Prepare the release**

   - Run:

     .. code-block:: bash

        uv run tools/prepare_release.py -c -i --base v{current_version} {new_version}

   - Replace ``{current_version}`` with the current version (e.g., ``1.2.3``).
   - Replace ``{new_version}`` with the new version (e.g., ``1.2.4``).
   - Example: ``uv run tools/prepare_release.py -c -i --base v1.4.4 1.4.5``

5. **Run linters and formatters**

   - Ensure code style compliance:

     .. code-block:: bash

        make lint

6. **Clean up the changelog**

   - Open ``docs/changelog.rst`` and remove any placeholder comments, such as:

     .. code-block:: rst

        <!-- By submitting this pull request, you agree to ... -->
        <!-- Please add in issue numbers this pull request will close ... -->

7. **Commit the release**

   - Create a new branch:

     .. code-block:: bash

        git checkout -b v{new_version}

   - Commit the changes:

     .. code-block:: bash

        git commit -am "chore(release): bump to v{new_version}"

8. **Open a pull request**

   - Push the branch and create a PR into ``main``.
   - Merge once CI checks pass.

9.  **Verify the release draft**

    - Once merged, a draft release will be created under ``Releases`` on GitHub.
    - Edit and publish it.

10. **Publish to PyPI**

    - Approve the ``Latest Release`` workflow under ``Actions`` to publish the package to PyPI.

Creating a pre-release
----------------------

Use pre-releases to publish alpha, beta, or release candidate versions. These follow
`PEP 440 <https://peps.python.org/pep-0440/>`_ pre-release format (e.g., ``1.10.0a1``, ``1.10.0b1``, ``1.10.0rc1``).

1. **Bump to a pre-release version**

   .. code-block:: bash

      make pre-release version=1.10.0a1    # First alpha
      make pre-release version=1.10.0a2    # Second alpha
      make pre-release version=1.10.0b1    # First beta
      make pre-release version=1.10.0rc1   # First release candidate

2. **Commit and push**

   .. code-block:: bash

      git add -A && git commit -m "chore(release): bump to v1.10.0a1"
      git push origin HEAD

3. **Create a GitHub pre-release**

   .. code-block:: bash

      gh release create v1.10.0a1 --prerelease --title "v1.10.0a1"

4. **PyPI behavior**

   PyPI automatically marks PEP 440 pre-release versions:

   - Users **won't** get pre-releases via ``pip install advanced-alchemy``
   - Users can opt-in via ``pip install --pre advanced-alchemy``
   - Or pin explicitly: ``pip install advanced-alchemy==1.10.0a1``

Graduating from pre-release to stable
++++++++++++++++++++++++++++++++++++++

From the last release candidate, bump the ``pre`` part to move past ``rc`` to ``stable``:

.. code-block:: bash

   make release bump=pre    # e.g. 1.10.0rc1 → 1.10.0

Or skip to the next stable version directly:

.. code-block:: bash

   make release bump=patch  # From any version → next patch
   make release bump=minor  # From any version → next minor

Then follow the standard `Creating a new release`_ steps above.

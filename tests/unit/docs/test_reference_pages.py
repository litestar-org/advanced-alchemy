"""Unit tests for curated Sphinx API reference pages, HTML byte budgets, and TOC limits."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

import pytest
from sphinx.util.inventory import InventoryFile

from tools.docs.update_inventories import _ByteStream
from tools.docs.verify_docs_artifacts import DocsArtifactVerifier, DocsBudgetConfig

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCS_DIR = REPO_ROOT / "docs"
REFERENCE_DIR = DOCS_DIR / "reference"
BUILD_HTML_DIR = REPO_ROOT / "docs" / "_build" / "html"
BUILD_REFERENCE_DIR = BUILD_HTML_DIR / "reference"
BUDGET_CONFIG = DocsBudgetConfig()
REFERENCE_BYTE_OVERRIDES = dict(BUDGET_CONFIG.reference_html_byte_overrides)
MAX_REFERENCE_HTML_BYTES = BUDGET_CONFIG.max_reference_html_bytes
MAX_TOC_ITEMS = BUDGET_CONFIG.max_reference_toc_items


def _extract_h2_headings(rst_text: str) -> list[str]:
    """Return H2 section titles underlined with ``---`` in a reStructuredText document."""
    lines = rst_text.splitlines()
    headings: list[str] = []
    for idx in range(1, len(lines)):
        underline = lines[idx].strip()
        title = lines[idx - 1].strip()
        if title and len(underline) >= len(title) and set(underline) == {"-"}:
            headings.append(title)
    return headings


def _count_rside_toc_items(html_text: str) -> int:
    """Return the number of ``<li>`` items rendered inside the Shibuya ``.sy-rside`` local TOC."""
    match = re.search(r'<aside[^>]*class="[^"]*sy-rside[^"]*"[^>]*>(.*?)</aside>', html_text, re.DOTALL)
    if match is None:
        return 0
    return len(re.findall(r"<li\b", match.group(1)))


@pytest.mark.parametrize(
    "page",
    [
        "repository.rst",
        "repository_query.rst",
        "repository_protocols.rst",
        "repository_memory.rst",
        "service.rst",
        "service_read.rst",
        "filters.rst",
        "operations.rst",
        "exceptions.rst",
        "base.rst",
        "types.rst",
        "types_storage.rst",
        "types_security.rst",
        "cache.rst",
        "routing.rst",
        "utils.rst",
        "extensions/litestar/index.rst",
        "extensions/litestar/plugins.rst",
        "extensions/litestar/store.rst",
        "extensions/litestar/dto.rst",
        "extensions/fastapi/index.rst",
        "extensions/sanic/index.rst",
        "extensions/starlette/index.rst",
        "extensions/flask/index.rst",
    ],
)
def test_repository_and_service_reference_directive_hygiene(page: str) -> None:
    """Verify curated reference pages use H2 categories and explicit directives."""
    content = (REFERENCE_DIR / page).read_text(encoding="utf-8")
    h2_headings = _extract_h2_headings(content)
    assert 2 <= len(h2_headings) <= 5
    assert ":no-inherited-members:" in content
    assert ":imported-members:" not in content
    assert ":undoc-members:" not in content
    assert ":no-index:" not in content


def test_extensions_index_registers_package_module() -> None:
    """Verify docs/reference/extensions/index.rst registers the advanced_alchemy.extensions module."""
    content = (REFERENCE_DIR / "extensions" / "index.rst").read_text(encoding="utf-8")
    assert ".. py:module:: advanced_alchemy.extensions" in content


def test_litestar_store_qualifies_improperly_configured_exception() -> None:
    """Verify docs/reference/extensions/litestar/store.rst qualifies ImproperlyConfiguredException."""
    content = (REFERENCE_DIR / "extensions" / "litestar" / "store.rst").read_text(encoding="utf-8")
    assert ":exc:`litestar.exceptions.ImproperlyConfiguredException`" in content


def test_exceptions_reference_contains_qualified_sqlalchemy_xrefs() -> None:
    """Verify docs/reference/exceptions.rst includes qualified SQLAlchemy exception cross-references."""
    content = (REFERENCE_DIR / "exceptions.rst").read_text(encoding="utf-8")
    assert ":exc:`sqlalchemy.exc.IntegrityError`" in content
    assert ":exc:`sqlalchemy.exc.OperationalError`" in content


def test_base_module_and_classes_present_in_objects_inv() -> None:
    """Verify removing :no-index: from base.rst, routing.rst, utils.rst, and plugins.rst restores objects.inv entries."""
    DocsArtifactVerifier.ensure_built_html(BUILD_HTML_DIR, DOCS_DIR)
    inv_path = BUILD_HTML_DIR / "objects.inv"
    assert inv_path.is_file()
    inventory = InventoryFile.load(_ByteStream(inv_path.read_bytes()), "https://example.com/", urljoin)
    modules = inventory.get("py:module", {})
    classes = inventory.get("py:class", {})
    assert "advanced_alchemy.base" in modules
    assert "advanced_alchemy.routing" in modules
    assert "advanced_alchemy.utils" in modules
    assert "advanced_alchemy.utils.dataclass" in modules
    assert "advanced_alchemy.utils.fixtures" in modules
    assert "advanced_alchemy.extensions" in modules
    assert "advanced_alchemy.extensions.litestar" in modules
    assert "advanced_alchemy.extensions.litestar.plugins" in modules
    assert "advanced_alchemy.extensions.litestar.dto" in modules
    assert "advanced_alchemy.extensions.fastapi" in modules
    assert "advanced_alchemy.extensions.sanic" in modules
    assert "advanced_alchemy.extensions.starlette" in modules
    assert "advanced_alchemy.extensions.flask" in modules
    assert "advanced_alchemy.cli" in modules
    assert "advanced_alchemy.extensions.litestar.cli" in modules
    assert "advanced_alchemy.base.UUIDBase" in classes
    assert "advanced_alchemy.routing.RoutingAsyncSession" in classes
    assert "advanced_alchemy.utils.dataclass.Empty" in classes
    assert "advanced_alchemy.extensions.litestar.plugins.SQLAlchemyPlugin" in classes
    assert "advanced_alchemy.extensions.litestar.dto.SQLAlchemyDTO" in classes
    assert "advanced_alchemy.extensions.fastapi.AdvancedAlchemy" in classes
    assert "advanced_alchemy.extensions.sanic.AdvancedAlchemy" in classes
    assert "advanced_alchemy.extensions.starlette.AdvancedAlchemy" in classes
    assert "advanced_alchemy.extensions.flask.AdvancedAlchemy" in classes


@pytest.mark.parametrize(
    "html_page",
    [
        "repository.html",
        "repository_query.html",
        "repository_protocols.html",
        "repository_memory.html",
        "service.html",
        "service_read.html",
        "service_conversion.html",
        "filters.html",
        "cursor_pagination.html",
        "operations.html",
        "exceptions.html",
        "base.html",
        "types.html",
        "types_storage.html",
        "types_security.html",
        "cache.html",
        "routing.html",
        "fixtures.html",
        "utils.html",
        "extensions/litestar/index.html",
        "extensions/litestar/plugins.html",
        "extensions/litestar/store.html",
        "extensions/litestar/dto.html",
        "extensions/fastapi/index.html",
        "extensions/sanic/index.html",
        "extensions/starlette/index.html",
        "extensions/flask/index.html",
        "cli.html",
        "extensions/litestar/cli.html",
    ],
)
def test_repository_and_service_built_html_and_toc_budgets(html_page: str) -> None:
    """Verify built HTML pages stay within the 120 KB byte budget and 14-item right-rail TOC cap."""
    DocsArtifactVerifier.ensure_built_html(BUILD_HTML_DIR, DOCS_DIR)
    html_path = BUILD_REFERENCE_DIR / html_page
    assert html_path.is_file(), f"Missing built HTML file: {html_path}"
    size_bytes = html_path.stat().st_size
    max_bytes = REFERENCE_BYTE_OVERRIDES.get(f"reference/{html_page}", MAX_REFERENCE_HTML_BYTES)
    assert size_bytes <= max_bytes, f"{html_page} is {size_bytes} B (> {max_bytes} B)"

    html_text = html_path.read_text(encoding="utf-8")
    toc_items = _count_rside_toc_items(html_text)
    assert 1 <= toc_items <= MAX_TOC_ITEMS, f"{html_page} has {toc_items} TOC items (expected 1..{MAX_TOC_ITEMS})"


def test_cli_click_directives_and_reference_index() -> None:
    """Verify cli.rst and extensions/litestar/cli.rst use .. click:: directives and index.rst registers them."""
    cli_content = (REFERENCE_DIR / "cli.rst").read_text(encoding="utf-8")
    assert ".. py:module:: advanced_alchemy.cli" in cli_content
    assert ".. click:: advanced_alchemy.cli:get_alchemy_group" in cli_content
    assert ":prog: alchemy" in cli_content
    assert ":nested: full" in cli_content

    litestar_cli_content = (REFERENCE_DIR / "extensions" / "litestar" / "cli.rst").read_text(encoding="utf-8")
    assert ".. py:module:: advanced_alchemy.extensions.litestar.cli" in litestar_cli_content
    assert ".. click:: advanced_alchemy.extensions.litestar.cli:database_group" in litestar_cli_content
    assert ":prog: litestar database" in litestar_cli_content
    assert ":nested: full" in litestar_cli_content

    index_content = (REFERENCE_DIR / "index.rst").read_text(encoding="utf-8")
    assert "repository_memory" in index_content
    assert "cli" in index_content

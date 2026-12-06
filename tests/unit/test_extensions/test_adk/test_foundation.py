import importlib
import sys

import pytest

from tests.helpers import purge_module


@pytest.mark.skipif(sys.version_info < (3, 10), reason="google-adk v2 requires Python 3.10+")
def test_adk_extension_imports_on_supported_python() -> None:
    adk = importlib.import_module("advanced_alchemy.extensions.adk")

    assert adk.DEFAULT_MAX_KEY_LENGTH == 128
    assert adk.DEFAULT_MAX_VARCHAR_LENGTH == 256
    assert adk.MIN_GOOGLE_ADK_VERSION == "2.0.0"
    assert adk.ADKSessionModelMixin.__abstract__ is True
    assert issubclass(adk.StaleSessionError, ValueError)


def test_adk_extension_rejects_python_before_adk_supported_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    purge_module(["advanced_alchemy.extensions.adk"], __file__)
    monkeypatch.setattr(sys, "version_info", (3, 9, 0, "final", 0))

    with pytest.raises(RuntimeError, match=r"requires Python 3\.10 or later"):
        importlib.import_module("advanced_alchemy.extensions.adk")

    purge_module(["advanced_alchemy.extensions.adk"], __file__)

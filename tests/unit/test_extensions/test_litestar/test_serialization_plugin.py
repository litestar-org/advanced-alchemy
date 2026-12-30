import copy
import pickle
import subprocess
import sys
import threading
from types import ModuleType
from typing import Annotated, Any, Callable, cast
from unittest.mock import patch

import msgspec
import pytest
from litestar import Litestar, get, post
from litestar.config.app import AppConfig
from litestar.params import JSONBody
from litestar.plugins import InitPluginProtocol, SerializationPlugin
from litestar.status_codes import HTTP_200_OK
from litestar.testing import RequestFactory, create_test_client
from litestar.typing import FieldDefinition
from pydantic import BaseModel
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

import advanced_alchemy.typing as aa_typing
from advanced_alchemy.base import UUIDAuditBase
from advanced_alchemy.extensions.litestar import (
    SQLAlchemyAsyncConfig,
    SQLAlchemyInitPlugin,
    SQLAlchemySerializationPlugin,
)
from advanced_alchemy.extensions.litestar.dto import SQLAlchemyDTO, SQLAlchemyDTOConfig
from advanced_alchemy.service.pagination import CursorPagination, OffsetPagination
from advanced_alchemy.typing import _UUIDUtilsStub


def test_serialization_plugin_implements_both_protocols() -> None:
    """It is registered as both a SerializationPlugin and an InitPluginProtocol."""
    plugin = SQLAlchemySerializationPlugin()
    assert isinstance(plugin, SerializationPlugin)
    assert isinstance(plugin, InitPluginProtocol)


def test_init_plugin_preserves_legacy_uuid_type_encoder_registration() -> None:
    """``SQLAlchemyInitPlugin`` keeps the direct-registration UUID encoders."""
    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")
    plugin = SQLAlchemyInitPlugin(config=config)

    class FakeType:
        pass

    class OtherType:
        pass

    def fake_encoder(_: Any) -> str:
        return "fake"

    def other_encoder(_: Any) -> str:
        return "other"

    def override_encoder(_: Any) -> str:
        return "override"

    def fake_predicate(_: Any) -> bool:
        return False

    def fake_decoder(_t: type, _v: Any) -> Any:
        return None

    def user_predicate(_: Any) -> bool:
        return False

    def user_decoder(_t: type, _v: Any) -> Any:
        return None

    with (
        patch(
            "advanced_alchemy.extensions.litestar.plugins.serialization._get_aa_litestar_type_encoders",
            return_value={FakeType: fake_encoder, OtherType: other_encoder},
        ),
        patch(
            "advanced_alchemy.extensions.litestar.plugins.serialization._get_aa_type_decoders",
            return_value=[(fake_predicate, fake_decoder)],
        ),
    ):
        app_config = AppConfig(
            type_encoders={FakeType: override_encoder},
            type_decoders=[(user_predicate, user_decoder)],
        )
        plugin.on_app_init(app_config)

    assert app_config.type_encoders is not None
    assert app_config.type_encoders[FakeType] == override_encoder
    assert app_config.type_encoders[OtherType] == other_encoder
    assert app_config.type_decoders == [
        (user_predicate, user_decoder),
        (fake_predicate, fake_decoder),
    ]


async def test_aa_type_encoders_merging_logic() -> None:
    """Built-in AA encoders are added; user encoders override on collision."""

    class FakeType:
        pass

    def fake_encoder(_: Any) -> str:
        return "fake"

    with patch(
        "advanced_alchemy.extensions.litestar.plugins.serialization._get_aa_type_encoders",
        return_value={FakeType: fake_encoder},
    ):
        plugin = SQLAlchemySerializationPlugin()

        # 1. No user encoders: built-in is added.
        app_config = AppConfig()
        plugin.on_app_init(app_config)
        assert app_config.type_encoders is not None
        assert app_config.type_encoders[FakeType] == fake_encoder

        # 2. User encoder for a different type: both coexist.
        class OtherType:
            pass

        def other_encoder(_: Any) -> str:
            return "other"

        app_config = AppConfig(type_encoders={OtherType: other_encoder})
        plugin.on_app_init(app_config)
        assert app_config.type_encoders is not None
        assert app_config.type_encoders[FakeType] == fake_encoder
        assert app_config.type_encoders[OtherType] == other_encoder

        # 3. User encoder OVERRIDES the AA built-in.
        def override_encoder(_: Any) -> str:
            return "override"

        app_config = AppConfig(type_encoders={FakeType: override_encoder})
        plugin.on_app_init(app_config)
        assert app_config.type_encoders is not None
        assert app_config.type_encoders[FakeType] == override_encoder


async def test_aa_type_decoders_merging_logic() -> None:
    """Built-in AA decoders are added; user decoders take precedence."""

    def fake_predicate(_: Any) -> bool:
        return False

    def fake_decoder(_t: type, _v: Any) -> Any:
        return None

    def user_predicate(_: Any) -> bool:
        return False

    def user_decoder(_t: type, _v: Any) -> Any:
        return None

    with patch(
        "advanced_alchemy.extensions.litestar.plugins.serialization._get_aa_type_decoders",
        return_value=[(fake_predicate, fake_decoder)],
    ):
        plugin = SQLAlchemySerializationPlugin()

        # User decoders must be ordered FIRST because Litestar uses the first
        # matching predicate when resolving decoders.
        app_config = AppConfig(type_decoders=[(user_predicate, user_decoder)])
        plugin.on_app_init(app_config)
        assert app_config.type_decoders is not None
        assert app_config.type_decoders == [
            (user_predicate, user_decoder),
            (fake_predicate, fake_decoder),
        ]


def test_aa_type_decoder_registration_is_idempotent() -> None:
    """``SQLAlchemyInitPlugin`` and ``SQLAlchemySerializationPlugin`` can both run."""
    config = SQLAlchemyAsyncConfig(connection_string="sqlite+aiosqlite:///:memory:")

    def fake_predicate(_: Any) -> bool:
        return False

    def fake_decoder(_t: type, _v: Any) -> Any:
        return None

    decoder = (fake_predicate, fake_decoder)

    with patch(
        "advanced_alchemy.extensions.litestar.plugins.serialization._get_aa_type_decoders",
        return_value=[decoder],
    ):
        app_config = AppConfig()
        SQLAlchemyInitPlugin(config=config).on_app_init(app_config)
        SQLAlchemySerializationPlugin().on_app_init(app_config)

    assert app_config.type_decoders == [decoder]


async def test_real_asyncpg_encoder_integration() -> None:
    """Real asyncpg pgproto.UUID gets registered when asyncpg is installed."""
    pgproto = pytest.importorskip("asyncpg.pgproto.pgproto")

    plugin = SQLAlchemySerializationPlugin()
    app_config = AppConfig()
    plugin.on_app_init(app_config)

    assert app_config.type_encoders is not None
    assert pgproto.UUID in app_config.type_encoders
    assert app_config.type_encoders[pgproto.UUID] is str


async def test_real_uuid_utils_encoder_integration() -> None:
    """Real uuid_utils.UUID gets registered when uuid_utils is installed."""
    uuid_utils = pytest.importorskip("uuid_utils")

    plugin = SQLAlchemySerializationPlugin()
    app_config = AppConfig()
    plugin.on_app_init(app_config)

    assert app_config.type_encoders is not None
    assert uuid_utils.UUID in app_config.type_encoders
    assert app_config.type_encoders[uuid_utils.UUID] is str


async def test_serialization_plugin(
    create_module: Callable[[str], ModuleType],
    request_factory: RequestFactory,
) -> None:
    module = create_module(
        """
from __future__ import annotations

from typing import Dict, List, Set, Tuple, Type, List

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from litestar import Litestar, get, post
from litestar.params import JSONBody
from advanced_alchemy.extensions.litestar import SQLAlchemySerializationPlugin

class Base(DeclarativeBase):
    id: Mapped[int] = mapped_column(primary_key=True)

class A(Base):
    __tablename__ = "a"
    a: Mapped[str]

@post("/a")
def post_handler(data: JSONBody[A]) -> A:
    return data

@get("/a")
def get_handler() -> List[A]:
    return [A(id=1, a="test"), A(id=2, a="test2")]

@get("/a/1")
def get_a() -> A:
    return A(id=1, a="test")
""",
    )
    with create_test_client(
        route_handlers=[module.post_handler, module.get_handler, module.get_a],
        plugins=[SQLAlchemySerializationPlugin()],
    ) as client:
        response = client.post("/a", json={"id": 1, "a": "test"})
        assert response.status_code == 201
        assert response.json() == {"id": 1, "a": "test"}
        response = client.get("/a")
        assert response.json() == [{"id": 1, "a": "test"}, {"id": 2, "a": "test2"}]
        response = client.get("/a/1")
        assert response.json() == {"id": 1, "a": "test"}


class User(UUIDAuditBase):
    first_name: Mapped[str] = mapped_column(String(200))


def test_pagination_serialization() -> None:
    users = [User(first_name="ASD"), User(first_name="qwe")]

    @get("/paginated")
    async def paginated_handler() -> OffsetPagination[User]:
        return OffsetPagination[User](items=users, limit=2, offset=0, total=2)

    with create_test_client(paginated_handler, plugins=[SQLAlchemySerializationPlugin()]) as client:
        response = client.get("/paginated")
        assert response.status_code == HTTP_200_OK


def test_serialization_plugin_create_dto_is_thread_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify concurrent create_dto_for_type calls synchronize cleanly."""
    plugin = SQLAlchemySerializationPlugin()
    field_def = FieldDefinition.from_annotation(User)
    creation_count = 0
    first_entered = threading.Event()
    peers_ready = threading.Barrier(7, timeout=2)
    peer_attempting = threading.Event()
    results: list[type[Any]] = []
    errors: list[BaseException] = []
    results_lock = threading.Lock()
    original_get_config = SQLAlchemyDTO.get_config_for_model_type.__func__

    @classmethod  # type: ignore[misc]
    def _tracked_get_config(cls: type[SQLAlchemyDTO[Any]], config: Any, model_type: Any) -> Any:
        nonlocal creation_count
        with results_lock:
            creation_count += 1
            is_first = creation_count == 1
        if is_first:
            first_entered.set()
            assert peer_attempting.wait(timeout=2)
        return original_get_config(cls, config, model_type)

    monkeypatch.setattr(SQLAlchemyDTO, "get_config_for_model_type", _tracked_get_config)

    def _first() -> None:
        try:
            dto_cls = plugin.create_dto_for_type(field_def)
            with results_lock:
                results.append(dto_cls)
        except BaseException as exc:
            with results_lock:
                errors.append(exc)

    def _peer() -> None:
        try:
            assert first_entered.wait(timeout=2)
            if peers_ready.wait() == 0:
                peer_attempting.set()
            dto_cls = plugin.create_dto_for_type(field_def)
            with results_lock:
                results.append(dto_cls)
        except BaseException as exc:
            with results_lock:
                errors.append(exc)

    threads = [threading.Thread(target=_first), *(threading.Thread(target=_peer) for _ in range(7))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert errors == []
    assert creation_count == 1
    assert len(results) == 8
    assert all(dto_cls is results[0] for dto_cls in results)


class _SlottedSubPlugin(SQLAlchemySerializationPlugin):
    __slots__ = ("__policy", "items", "unset")

    def __init__(self) -> None:
        super().__init__()
        self.items = [1, 2]
        self.__policy = "custom"

    @property
    def policy(self) -> str:
        return self.__policy


class _CustomPluginWithDict(_SlottedSubPlugin):
    label: str


def test_serialization_plugin_supports_deepcopy_pickle_and_uninitialized_subclass() -> None:
    """Verify SQLAlchemySerializationPlugin can be copied, pickled, and subclassed without super().__init__."""
    plugin = SQLAlchemySerializationPlugin()
    field_def = FieldDefinition.from_annotation(User)

    copied = copy.deepcopy(plugin)
    restored = pickle.loads(pickle.dumps(plugin))
    assert copied.create_dto_for_type(field_def) is not None
    assert restored.create_dto_for_type(field_def) is not None

    class _CustomPlugin(SQLAlchemySerializationPlugin):
        def __init__(self) -> None:
            self._type_dto_map = {}

    assert _CustomPlugin().create_dto_for_type(field_def) is not None


@pytest.mark.parametrize("clone", [copy.deepcopy, pytest.param(lambda p: pickle.loads(pickle.dumps(p)), id="pickle")])
def test_serialization_plugin_preserves_subclass_state(clone: Callable[[Any], Any]) -> None:
    plugin = _CustomPluginWithDict()
    plugin.label = "primary"
    restored = clone(plugin)
    assert restored.label == "primary"
    assert restored.policy == "custom"
    assert restored.items == [1, 2]
    assert restored.items is not plugin.items
    assert not hasattr(restored, "unset")
    assert restored._type_dto_lock is not plugin._type_dto_lock
    assert restored.create_dto_for_type(FieldDefinition.from_annotation(User)) is not None


@pytest.mark.parametrize(
    ("uuid_installed", "use_stub", "expect_active"),
    [
        (True, False, True),
        (False, False, False),
        (True, True, False),
    ],
)
def test_serialization_plugin_uuid_utils_states(
    monkeypatch: pytest.MonkeyPatch,
    uuid_installed: bool,
    use_stub: bool,
    expect_active: bool,
) -> None:
    """Verify uuid_utils encoder/decoder registration handles installed, uninstalled, and stubbed states."""

    class _FakeUUIDUtils:
        pass

    monkeypatch.setattr(aa_typing, "UUID_UTILS_INSTALLED", uuid_installed)
    if use_stub:
        monkeypatch.setattr(aa_typing, "UUIDUtils", _UUIDUtilsStub)
    elif uuid_installed:
        monkeypatch.setattr(aa_typing, "UUIDUtils", _FakeUUIDUtils)

    app_config = SQLAlchemySerializationPlugin().on_app_init(AppConfig())
    encoders = app_config.type_encoders or {}
    decoders = list(app_config.type_decoders or ())

    if expect_active:
        assert _FakeUUIDUtils in encoders
        matching = [predicate for predicate, _ in decoders if predicate(_FakeUUIDUtils)]
        assert len(matching) == 1
        assert matching[0](object) is False
    else:
        assert _FakeUUIDUtils not in encoders
        assert _UUIDUtilsStub not in encoders
        assert not any(predicate(_FakeUUIDUtils) for predicate, _ in decoders)


def test_serialization_plugin_syncs_lazy_optional_default_encoders() -> None:
    """Verify Litestar serialization plugin loads installed pydantic/numpy encoders even if not pre-imported."""
    script = """
import importlib.util
import sys
import advanced_alchemy.utils.serialization

assert "pydantic" not in sys.modules
assert "numpy" not in sys.modules

from litestar.config.app import AppConfig
from advanced_alchemy.extensions.litestar import SQLAlchemySerializationPlugin

has_pydantic = importlib.util.find_spec("pydantic") is not None
has_numpy = importlib.util.find_spec("numpy") is not None

app_config = AppConfig()
SQLAlchemySerializationPlugin().on_app_init(app_config)
assert app_config.type_encoders is not None
if has_pydantic:
    from pydantic import BaseModel

    assert BaseModel in app_config.type_encoders
if has_numpy:
    import numpy as np

    assert np.ndarray in app_config.type_encoders
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


class _OpenAPIItemStruct(msgspec.Struct):
    name: str


class _OpenAPIItemModel(BaseModel):
    name: str


def _resolve_openapi_schema(document: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    if "$ref" not in node:
        return node
    component_name = node["$ref"].rsplit("/", 1)[-1]
    return cast("dict[str, Any]", document["components"]["schemas"][component_name])


@pytest.mark.parametrize(
    ("path", "expected_keys", "expected_item_key"),
    [
        ("/offset-struct", {"items", "limit", "offset", "total"}, "name"),
        ("/offset-pydantic", {"items", "limit", "offset", "total"}, "name"),
        (
            "/cursor-struct",
            {"items", "limit", "next_cursor", "previous_cursor", "has_next", "has_previous"},
            "name",
        ),
        ("/offset-orm", {"items", "limit", "offset", "total"}, "first_name"),
    ],
)
def test_openapi_pagination_schemas(path: str, expected_keys: set[str], expected_item_key: str) -> None:
    """Verify OpenAPI schemas for offset and cursor pagination containers across Litestar 2.x and 3.0."""

    @get("/offset-struct", sync_to_thread=False)
    def offset_struct() -> OffsetPagination[_OpenAPIItemStruct]:
        raise NotImplementedError

    @get("/offset-pydantic", sync_to_thread=False)
    def offset_pydantic() -> OffsetPagination[_OpenAPIItemModel]:
        raise NotImplementedError

    @get("/cursor-struct", sync_to_thread=False)
    def cursor_struct() -> CursorPagination[_OpenAPIItemStruct]:
        raise NotImplementedError

    @get("/offset-orm", sync_to_thread=False)
    def offset_orm() -> OffsetPagination[User]:
        raise NotImplementedError

    app = Litestar(
        route_handlers=[offset_struct, offset_pydantic, cursor_struct, offset_orm],
        plugins=[SQLAlchemySerializationPlugin()],
    )
    document = app.openapi_schema.to_schema()
    response_schema_node = document["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    resolved = _resolve_openapi_schema(document, response_schema_node)

    assert resolved["type"] == "object"
    assert expected_keys.issubset(resolved["properties"].keys())
    items_schema = resolved["properties"]["items"]
    assert items_schema["type"] == "array"
    item_schema = _resolve_openapi_schema(document, items_schema["items"])
    assert expected_item_key in item_schema["properties"]


def test_openapi_sqlalchemy_dto_request_and_response_schemas() -> None:
    """Verify OpenAPI request and response schemas for SQLAlchemyDTO across Litestar 2.x and 3.0."""
    write_dto = SQLAlchemyDTO[Annotated[User, SQLAlchemyDTOConfig(exclude={"id", "created_at", "updated_at"})]]
    return_dto = SQLAlchemyDTO[User]

    @post("/users", dto=write_dto, return_dto=return_dto, sync_to_thread=False)
    def create_user(data: JSONBody[User]) -> User:
        return data

    app = Litestar(route_handlers=[create_user], plugins=[SQLAlchemySerializationPlugin()])
    document = app.openapi_schema.to_schema()
    operation = document["paths"]["/users"]["post"]
    req_schema = _resolve_openapi_schema(document, operation["requestBody"]["content"]["application/json"]["schema"])
    res_schema = _resolve_openapi_schema(
        document, operation["responses"]["201"]["content"]["application/json"]["schema"]
    )

    assert "first_name" in req_schema["properties"]
    assert "id" not in req_schema["properties"]
    assert {"id", "first_name", "created_at", "updated_at"}.issubset(res_schema["properties"].keys())

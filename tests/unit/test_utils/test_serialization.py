"""Unit tests for the configurable serialization module."""

from __future__ import annotations

import datetime as dt
import importlib
import json
import subprocess
import sys
import threading
import time
import warnings
from collections import OrderedDict
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from ipaddress import IPv4Address, IPv4Interface, IPv4Network, IPv6Address, IPv6Interface, IPv6Network
from pathlib import Path, PurePath
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, select

import advanced_alchemy.typing as aa_typing
from advanced_alchemy.typing import (
    ATTRS_INSTALLED,
    MSGSPEC_INSTALLED,
    NUMPY_INSTALLED,
    ORJSON_INSTALLED,
    PYDANTIC_INSTALLED,
)
from advanced_alchemy.utils import serialization
from advanced_alchemy.utils.dataclass import Empty
from advanced_alchemy.utils.serialization import (
    DEFAULT_TYPE_ENCODERS,
    JSONSerializer,
    MsgspecSerializer,
    OrjsonSerializer,
    SchemaDumpConfig,
    StandardLibSerializer,
    TypeEncodersMap,
    convert_date_to_iso,
    convert_datetime_to_gmt_iso,
    decode_complex_type,
    decode_json,
    encode_complex_type,
    encode_json,
    get_serializer,
    schema_dump,
)


class MyEnum(Enum):
    """Test enum."""

    VALUE_A = "a"
    VALUE_B = "b"


class CustomType:
    """Custom type for testing type encoders."""

    def __init__(self, value: str) -> None:
        self.value = value


class ChildCustomType(CustomType):
    """Child class to test MRO lookup."""


def test_convert_datetime_to_gmt_iso_naive() -> None:
    dt_value = dt.datetime(2025, 12, 17, 10, 30, 0)
    assert convert_datetime_to_gmt_iso(dt_value) == "2025-12-17T10:30:00Z"


def test_convert_datetime_to_gmt_iso_aware() -> None:
    dt_value = dt.datetime(2025, 12, 17, 10, 30, 0, tzinfo=dt.timezone.utc)
    assert convert_datetime_to_gmt_iso(dt_value) == "2025-12-17T10:30:00Z"


def test_convert_date_to_iso() -> None:
    assert convert_date_to_iso(dt.date(2025, 12, 17)) == "2025-12-17"


def test_default_datetime_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[dt.datetime]
    assert encoder(dt.datetime(2025, 12, 17, 10, 30, 0)) == "2025-12-17T10:30:00Z"


def test_default_date_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[dt.date]
    assert encoder(dt.date(2025, 12, 17)) == "2025-12-17"


def test_default_time_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[dt.time]
    assert encoder(dt.time(10, 30, 0)) == "10:30:00"


def test_default_timedelta_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[dt.timedelta]
    assert encoder(dt.timedelta(hours=1, minutes=30)) == 5400.0


def test_default_decimal_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[Decimal]
    assert encoder(Decimal("123.456")) == "123.456"


def test_default_uuid_encoder() -> None:
    u = UUID("12345678-1234-5678-1234-567812345678")
    encoder = DEFAULT_TYPE_ENCODERS[UUID]
    assert encoder(u) == "12345678-1234-5678-1234-567812345678"


def test_default_path_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[Path]
    assert encoder(Path("/tmp/test.txt")) == "/tmp/test.txt"


def test_default_pure_path_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[PurePath]
    assert encoder(PurePath("/tmp/test.txt")) == "/tmp/test.txt"


def test_default_enum_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[Enum]
    assert encoder(MyEnum.VALUE_A) == "a"
    assert encoder(MyEnum.VALUE_B) == "b"


def test_default_bytes_encoder() -> None:
    encoder = DEFAULT_TYPE_ENCODERS[bytes]
    assert encoder(b"hello") == "hello"


def test_default_set_and_frozenset_encoders() -> None:
    assert DEFAULT_TYPE_ENCODERS[set]({1, 2, 3}) == [1, 2, 3]
    assert DEFAULT_TYPE_ENCODERS[frozenset](frozenset({"a"})) == ["a"]


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
def test_schema_dump_config_pydantic_exclude_unset_false_includes_defaults() -> None:
    """SchemaDumpConfig should pass exclude_unset through to Pydantic model_dump."""
    from pydantic import BaseModel

    class UpdateSchema(BaseModel):
        name: str
        is_admin: bool = False

    result = schema_dump(UpdateSchema(name="Ada"), config=SchemaDumpConfig(exclude_unset=False))

    assert result == {"name": "Ada", "is_admin": False}


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
def test_schema_dump_config_pydantic_missing_sentinel_is_excluded_by_default() -> None:
    """Pydantic MISSING remains sentinel-like under the default dump policy."""
    from pydantic import BaseModel

    missing_module = pytest.importorskip("pydantic.experimental.missing_sentinel")

    class UpdateSchema(BaseModel):
        name: str = "Ada"
        marker: Any = missing_module.MISSING

    result = schema_dump(UpdateSchema(), config=SchemaDumpConfig(exclude_unset=False))

    assert result == {"name": "Ada"}


def test_pydantic_missing_sentinel_is_unavailable_when_pydantic_support_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pydantic MISSING lookup should be skipped when Pydantic support is unavailable."""
    monkeypatch.setattr("advanced_alchemy.utils.serialization.PYDANTIC_INSTALLED", False)

    assert serialization._get_pydantic_missing_sentinel() is None


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
def test_schema_dump_pydantic_emits_no_warnings() -> None:
    """Dumping a Pydantic model with sentinels included must not emit deprecation warnings."""
    from pydantic import BaseModel

    class UpdateSchema(BaseModel):
        name: str = "Ada"

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert schema_dump(UpdateSchema(), exclude_unset=False) == {"name": "Ada"}


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_schema_dump_config_msgspec_exclude_sentinels() -> None:
    """SchemaDumpConfig should control msgspec UNSET sentinel filtering."""
    import msgspec

    class UpdateStruct(msgspec.Struct):
        name: Any = msgspec.UNSET
        is_admin: bool = False
        notes: Any = None

    data = UpdateStruct()

    assert schema_dump(data) == {"is_admin": False, "notes": None}
    assert schema_dump(data, config=SchemaDumpConfig(exclude_sentinels=False)) == {
        "name": msgspec.UNSET,
        "is_admin": False,
        "notes": None,
    }
    assert schema_dump(data, config=SchemaDumpConfig(exclude_defaults=True, exclude_sentinels=False)) == {}
    assert schema_dump(data, config=SchemaDumpConfig(exclude_none=True)) == {"is_admin": False}


def test_msgspec_struct_dump_skips_declared_fields_without_values() -> None:
    """msgspec-style declared fields without values should be skipped."""

    class UpdateStruct:
        __struct_fields__ = ("name",)
        __struct_defaults__ = ()

    data: Any = UpdateStruct()

    assert serialization._dump_msgspec_struct(data, SchemaDumpConfig()) == {}


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_schema_dump_exclude_unset_false_includes_msgspec_unset() -> None:
    """exclude_unset=False should include msgspec UNSET values for existing callers."""
    import msgspec

    class UpdateStruct(msgspec.Struct):
        name: Any = msgspec.UNSET

    assert schema_dump(UpdateStruct(), exclude_unset=False) == {"name": msgspec.UNSET}


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
def test_schema_dump_config_exclude_unset_false_filters_pydantic_missing_by_default() -> None:
    """SchemaDumpConfig(exclude_unset=False) should filter sentinels by default."""
    from pydantic import BaseModel

    missing_module = pytest.importorskip("pydantic.experimental.missing_sentinel")

    class UpdateSchema(BaseModel):
        marker: Any = missing_module.MISSING

    assert schema_dump(UpdateSchema(), config=SchemaDumpConfig(exclude_unset=False)) == {}


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="Pydantic not installed")
def test_schema_dump_config_pydantic_can_include_missing_sentinel() -> None:
    """SchemaDumpConfig should be able to include Pydantic MISSING when requested."""
    from pydantic import BaseModel

    missing_module = pytest.importorskip("pydantic.experimental.missing_sentinel")

    class UpdateSchema(BaseModel):
        name: str = "Ada"
        marker: Any = missing_module.MISSING

    assert schema_dump(
        UpdateSchema(),
        config=SchemaDumpConfig(exclude_unset=False, exclude_sentinels=False),
    ) == {"name": "Ada", "marker": missing_module.MISSING}


def test_schema_dump_config_dataclass_exclude_sentinels() -> None:
    """SchemaDumpConfig should apply Advanced Alchemy Empty filtering to dataclasses."""
    from dataclasses import dataclass

    @dataclass
    class UpdateDataclass:
        name: str
        is_admin: bool = False
        notes: Any = None
        marker: Any = Empty

    data = UpdateDataclass(name="Ada")

    assert schema_dump(data) == {"name": "Ada", "is_admin": False, "notes": None}
    assert schema_dump(data, config=SchemaDumpConfig(exclude_sentinels=False)) == {
        "name": "Ada",
        "is_admin": False,
        "notes": None,
        "marker": Empty,
    }
    assert schema_dump(data, config=SchemaDumpConfig(exclude_defaults=True, exclude_sentinels=False)) == {"name": "Ada"}
    assert schema_dump(data, config=SchemaDumpConfig(exclude_none=True)) == {"name": "Ada", "is_admin": False}


def test_schema_dump_config_dataclass_nested_instances() -> None:
    """Nested dataclass instances should be dumped recursively."""
    from dataclasses import dataclass

    @dataclass
    class ChildDataclass:
        name: str

    @dataclass
    class ParentDataclass:
        child: ChildDataclass
        is_admin: bool = False

    assert schema_dump(ParentDataclass(child=ChildDataclass(name="Ada"))) == {
        "child": {"name": "Ada"},
        "is_admin": False,
    }


@pytest.mark.skipif(not ATTRS_INSTALLED, reason="attrs not installed")
def test_schema_dump_config_attrs_exclude_defaults_and_none() -> None:
    """SchemaDumpConfig should apply default and None filtering to attrs instances."""
    from attrs import define

    @define
    class UpdateAttrs:
        name: str
        is_admin: bool = False
        notes: Any = None

    data = UpdateAttrs(name="Ada")

    assert schema_dump(data, config=SchemaDumpConfig(exclude_defaults=True)) == {"name": "Ada"}
    assert schema_dump(data, config=SchemaDumpConfig(exclude_none=True)) == {"name": "Ada", "is_admin": False}


@pytest.mark.skipif(not ATTRS_INSTALLED, reason="attrs not installed")
def test_schema_dump_config_attrs_exclude_sentinels() -> None:
    """SchemaDumpConfig should filter attrs NOTHING sentinel values."""
    from attrs import NOTHING, define

    @define
    class UpdateAttrs:
        name: str
        marker: Any

    data = UpdateAttrs(name="Ada", marker=NOTHING)

    assert schema_dump(data) == {"name": "Ada"}
    assert schema_dump(data, config=SchemaDumpConfig(exclude_sentinels=False, exclude_none=True)) == {
        "name": "Ada",
        "marker": NOTHING,
    }


@pytest.mark.skipif(
    not ATTRS_INSTALLED or not serialization.CATTRS_INSTALLED,
    reason="attrs and cattrs are not installed",
)
def test_schema_dump_config_attrs_without_filtering_uses_cattrs() -> None:
    """attrs instances without active filters should use cattrs when it is available."""
    from attrs import define

    @define
    class UpdateAttrs:
        name: str
        is_admin: bool = False

    assert schema_dump(
        UpdateAttrs(name="Ada"),
        config=SchemaDumpConfig(exclude_sentinels=False),
    ) == {"name": "Ada", "is_admin": False}


@pytest.mark.skipif(not ATTRS_INSTALLED, reason="attrs not installed")
def test_schema_dump_config_attrs_without_cattrs_uses_attrs_asdict(monkeypatch: pytest.MonkeyPatch) -> None:
    """attrs instances should still dump when cattrs is unavailable."""
    from attrs import define

    @define
    class UpdateAttrs:
        name: str
        is_admin: bool = False

    monkeypatch.setattr("advanced_alchemy.utils.serialization.CATTRS_INSTALLED", False)

    assert schema_dump(
        UpdateAttrs(name="Ada"),
        config=SchemaDumpConfig(exclude_sentinels=False),
    ) == {"name": "Ada", "is_admin": False}


def test_schema_dump_skips_pydantic_branch_when_pydantic_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """schema_dump should not rely on Pydantic APIs when Pydantic is unavailable."""

    class PydanticLike:
        def __init__(self) -> None:
            self.name = "Ada"

        def model_dump(self, **kwargs: Any) -> dict[str, Any]:
            msg = "model_dump should not be called when Pydantic is unavailable"
            raise AssertionError(msg)

    monkeypatch.setattr("advanced_alchemy.utils.serialization.PYDANTIC_INSTALLED", False)

    assert schema_dump(PydanticLike()) == {"name": "Ada"}


def test_schema_dump_skips_msgspec_branch_when_msgspec_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """schema_dump should not rely on msgspec APIs when msgspec is unavailable."""

    class MsgspecLike:
        __struct_fields__ = ("name",)

        def __init__(self) -> None:
            self.name = "Ada"

    monkeypatch.setattr("advanced_alchemy.utils.serialization.MSGSPEC_INSTALLED", False)

    assert schema_dump(MsgspecLike()) == {"name": "Ada"}


def test_schema_dump_skips_attrs_branch_when_attrs_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """schema_dump should not rely on attrs APIs when attrs is unavailable."""

    class AttrsLike:
        __attrs_attrs__ = ()

        def __init__(self) -> None:
            self.name = "Ada"

    monkeypatch.setattr("advanced_alchemy.utils.serialization.ATTRS_INSTALLED", False)

    assert schema_dump(AttrsLike()) == {"name": "Ada"}


@pytest.mark.parametrize(
    "value",
    [
        None,
        1,
        [1, 2],
        {},
    ],
)
def test_has_dict_attribute_rejects_values_without_instance_dict(value: Any) -> None:
    assert not serialization.has_dict_attribute(value)


def test_has_dict_attribute_accepts_plain_object() -> None:
    class PlainObject:
        def __init__(self) -> None:
            self.name = "Ada"

    assert serialization.has_dict_attribute(PlainObject())


def test_has_dict_attribute_rejects_slots_only_object() -> None:
    class SlotsOnlyObject:
        __slots__ = ("name",)

        def __init__(self) -> None:
            self.name = "Ada"

    assert not serialization.has_dict_attribute(SlotsOnlyObject())


def test_schema_dump_uses_instance_dict_fallback_for_plain_objects() -> None:
    class PlainObject:
        def __init__(self) -> None:
            self.name = "Ada"

    assert schema_dump(PlainObject()) == {"name": "Ada"}


def test_schema_dump_passes_through_slots_only_objects() -> None:
    class SlotsOnlyObject:
        __slots__ = ("name",)

        def __init__(self) -> None:
            self.name = "Ada"

    value = SlotsOnlyObject()
    result: Any = schema_dump(value)

    assert result is value


def test_serialization_module_does_not_import_public_dict_protocol() -> None:
    assert "DictProtocol" not in vars(serialization)


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        (IPv4Address, "192.168.1.1", "192.168.1.1"),
        (IPv4Interface, "192.168.1.1/24", "192.168.1.1/24"),
        (IPv4Network, "192.168.1.0/24", "192.168.1.0/24"),
        (IPv6Address, "::1", "::1"),
        (IPv6Interface, "::1/128", "::1/128"),
        (IPv6Network, "::/0", "::/0"),
    ],
)
def test_default_ip_address_encoders(kind: type, value: str, expected: str) -> None:
    encoder = DEFAULT_TYPE_ENCODERS[kind]
    assert encoder(kind(value)) == expected


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_encode_simple_dict() -> None:
    result = MsgspecSerializer().encode({"key": "value", "number": 42})
    assert result == '{"key":"value","number":42}'


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_encode_as_bytes() -> None:
    result = MsgspecSerializer().encode({"key": "value"}, as_bytes=True)
    assert isinstance(result, bytes)
    assert result == b'{"key":"value"}'


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_decode_string() -> None:
    serializer = MsgspecSerializer()
    assert serializer.decode('{"key":"value","number":42}') == {"key": "value", "number": 42}
    assert serializer.decode('{"key":"value","number":42}', decode_bytes=False) == {"key": "value", "number": 42}


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_decode_bytes() -> None:
    assert MsgspecSerializer().decode(b'{"key":"value"}') == {"key": "value"}


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_decode_bytes_passthrough() -> None:
    data = b'{"key":"value"}'
    assert MsgspecSerializer().decode(data, decode_bytes=False) is data


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_custom_type_encoders() -> None:
    custom_encoders: TypeEncodersMap = {CustomType: lambda x: {"custom_value": x.value}}
    serializer = MsgspecSerializer(type_encoders=custom_encoders)
    assert serializer.encode({"obj": CustomType("test")}) == '{"obj":{"custom_value":"test"}}'


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_custom_enc_hook() -> None:
    def my_hook(obj: Any) -> Any:
        if isinstance(obj, CustomType):
            return f"custom:{obj.value}"
        raise TypeError

    serializer = MsgspecSerializer(enc_hook=my_hook)
    assert serializer.encode({"obj": CustomType("test")}) == '{"obj":"custom:test"}'


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_mro_lookup() -> None:
    custom_encoders: TypeEncodersMap = {CustomType: lambda x: f"parent:{x.value}"}
    serializer = MsgspecSerializer(type_encoders=custom_encoders)
    assert serializer.encode({"obj": ChildCustomType("child")}) == '{"obj":"parent:child"}'


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_custom_type_encoders_override_native_values() -> None:
    serializer = MsgspecSerializer(
        type_encoders={
            Decimal: lambda _: "custom-decimal",
            UUID: lambda _: "custom-uuid",
            bytes: lambda _: "custom-bytes",
            dt.datetime: lambda _: "custom-datetime",
        }
    )

    result = json.loads(
        serializer.encode(
            {
                "decimal": Decimal("1.2"),
                "uuid": UUID("12345678-1234-5678-1234-567812345678"),
                "bytes": b"abc",
                "datetime": dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc),
            }
        )
    )

    assert result == {
        "decimal": "custom-decimal",
        "uuid": "custom-uuid",
        "bytes": "custom-bytes",
        "datetime": "custom-datetime",
    }


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_encode_simple_dict() -> None:
    assert OrjsonSerializer().encode({"key": "value", "number": 42}) == '{"key":"value","number":42}'


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_encode_as_bytes() -> None:
    result = OrjsonSerializer().encode({"key": "value"}, as_bytes=True)
    assert isinstance(result, bytes)
    assert result == b'{"key":"value"}'


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_decode_string() -> None:
    assert OrjsonSerializer().decode('{"key":"value","number":42}') == {"key": "value", "number": 42}


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_decode_bytes() -> None:
    assert OrjsonSerializer().decode(b'{"key":"value"}') == {"key": "value"}


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_decode_bytes_passthrough() -> None:
    data = b'{"key":"value"}'
    assert OrjsonSerializer().decode(data, decode_bytes=False) == data


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_custom_type_encoders() -> None:
    custom_encoders: TypeEncodersMap = {CustomType: lambda x: {"custom_value": x.value}}
    serializer = OrjsonSerializer(type_encoders=custom_encoders)
    assert serializer.encode({"obj": CustomType("test")}) == '{"obj":{"custom_value":"test"}}'


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
def test_orjson_mro_lookup() -> None:
    custom_encoders: TypeEncodersMap = {CustomType: lambda x: f"parent:{x.value}"}
    serializer = OrjsonSerializer(type_encoders=custom_encoders)
    parsed = json.loads(serializer.encode({"obj": ChildCustomType("child")}))
    assert parsed["obj"] == "parent:child"


@pytest.mark.skipif(not ORJSON_INSTALLED, reason="orjson not installed")
@pytest.mark.skipif(not NUMPY_INSTALLED, reason="numpy not installed")
def test_orjson_uses_numpy_option() -> None:
    """Cover the OPT_SERIALIZE_NUMPY branch in OrjsonSerializer.encode."""
    import numpy as np

    assert OrjsonSerializer().encode({"arr": np.array([1, 2, 3])}) == '{"arr":[1,2,3]}'


def test_stdlib_encode_simple_dict() -> None:
    assert StandardLibSerializer().encode({"key": "value", "number": 42}) == '{"key": "value", "number": 42}'


def test_stdlib_encode_as_bytes() -> None:
    result = StandardLibSerializer().encode({"key": "value"}, as_bytes=True)
    assert isinstance(result, bytes)
    assert result == b'{"key": "value"}'


def test_stdlib_decode_string() -> None:
    assert StandardLibSerializer().decode('{"key": "value", "number": 42}') == {"key": "value", "number": 42}


def test_stdlib_decode_bytes() -> None:
    assert StandardLibSerializer().decode(b'{"key": "value"}') == {"key": "value"}


def test_stdlib_decode_bytes_passthrough() -> None:
    data = b'{"key":"value"}'
    assert StandardLibSerializer().decode(data, decode_bytes=False) == data


def test_stdlib_custom_type_encoders() -> None:
    custom_encoders: TypeEncodersMap = {CustomType: lambda x: {"custom_value": x.value}}
    serializer = StandardLibSerializer(type_encoders=custom_encoders)
    assert serializer.encode({"obj": CustomType("test")}) == '{"obj": {"custom_value": "test"}}'


def test_stdlib_mro_lookup() -> None:
    custom_encoders: TypeEncodersMap = {CustomType: lambda x: f"parent:{x.value}"}
    serializer = StandardLibSerializer(type_encoders=custom_encoders)
    assert serializer.encode({"obj": ChildCustomType("child")}) == '{"obj": "parent:child"}'


def test_enc_hook_falls_back_to_str_for_unknown_types() -> None:
    """Types with no encoder use str() so msgspec/orjson don't raise."""
    hook = StandardLibSerializer()._create_enc_hook()

    class Plain:
        def __str__(self) -> str:
            return "plain-repr"

    assert hook(Plain()) == "plain-repr"


def test_enc_hook_raises_type_error_when_str_fails() -> None:
    """When str() itself raises, _create_enc_hook reports TypeError."""
    hook = StandardLibSerializer()._create_enc_hook()

    class Hostile:
        def __str__(self) -> str:
            msg = "boom"
            raise RuntimeError(msg)

    with pytest.raises(TypeError, match="Cannot serialize Hostile"):
        hook(Hostile())


def test_get_serializer_default_is_singleton() -> None:
    s1 = get_serializer()
    s2 = get_serializer()
    assert s1 is s2
    assert isinstance(s1, JSONSerializer)


def test_get_serializer_caches_by_configuration() -> None:
    encoders: TypeEncodersMap = {CustomType: lambda x: x.value}
    s1 = get_serializer(encoders)
    s2 = get_serializer(encoders)
    assert s1 is s2

    s3 = get_serializer({CustomType: lambda x: "other"})
    assert s3 is not s1


def test_get_serializer_caches_repeated_lookups() -> None:
    """A second call with the same encoders hits the cache branch."""
    encoders: TypeEncodersMap = {Decimal: str}
    a = get_serializer(encoders)
    b = get_serializer(encoders)
    assert a is b


def test_get_serializer_thread_safety() -> None:
    results: list[JSONSerializer] = []

    def worker() -> None:
        results.append(get_serializer())

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 10
    assert all(r is results[0] for r in results)


def test_get_serializer_default_initialization_is_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    import advanced_alchemy.utils.serialization as serialization_module

    created: list[JSONSerializer] = []
    creation_lock = threading.Lock()
    start_barrier = threading.Barrier(20)
    monkeypatch.setattr(serialization_module, "_default_serializer", None)

    def create_default_serializer() -> JSONSerializer:
        time.sleep(0.01)
        serializer = StandardLibSerializer()
        with creation_lock:
            created.append(serializer)
        return serializer

    monkeypatch.setattr(serialization_module, "_create_default_serializer", create_default_serializer)

    results: list[JSONSerializer] = []

    def worker() -> None:
        start_barrier.wait()
        results.append(serialization_module.get_serializer())

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(created) == 1
    assert len(results) == 20
    assert all(result is created[0] for result in results)


def test_encode_json_default() -> None:
    result = encode_json({"key": "value"})
    assert isinstance(result, str)
    assert "key" in result


def test_encode_json_with_type_encoders() -> None:
    result = encode_json({"obj": CustomType("test")}, type_encoders={CustomType: lambda x: x.value})
    assert result == '{"obj":"test"}'


def test_encode_json_custom_encoder_overrides_backend_native_type() -> None:
    result = encode_json({"x": Decimal("1.2")}, type_encoders={Decimal: lambda _: "custom"})
    assert result == '{"x":"custom"}'


def test_encode_json_as_bytes() -> None:
    result = encode_json({"key": "value", "amount": Decimal("2.5")}, as_bytes=True)
    assert isinstance(result, bytes)
    assert json.loads(result.decode("utf-8")) == {"key": "value", "amount": "2.5"}


def test_decode_json() -> None:
    assert decode_json('{"key":"value"}') == {"key": "value"}


def test_decode_json_bytes() -> None:
    assert decode_json(b'{"key":"value"}') == {"key": "value"}


def test_all_exports_present() -> None:
    from advanced_alchemy.utils.serialization import __all__

    expected = {
        "BaseModel",
        "DEFAULT_TYPE_ENCODERS",
        "FilterTypeT",
        "JSONSerializer",
        "ModelDTOT",
        "ModelDictListT",
        "ModelDictT",
        "MsgspecSerializer",
        "OrjsonSerializer",
        "StandardLibSerializer",
        "SupportedSchemaModel",
        "TypeEncodersMap",
        "convert_date_to_iso",
        "convert_datetime_to_gmt_iso",
        "decode_complex_type",
        "decode_json",
        "encode_complex_type",
        "encode_json",
        "get_serializer",
        "is_schema",
        "schema_dump",
    }
    assert expected.issubset(set(__all__))


def test_encode_complex_type_datetime() -> None:
    dt_value = dt.datetime(2025, 12, 17, 10, 30, 0)
    assert encode_complex_type(dt_value) == {"__type__": "datetime", "value": "2025-12-17T10:30:00"}


def test_encode_complex_type_date() -> None:
    d = dt.date(2025, 12, 17)
    assert encode_complex_type(d) == {"__type__": "date", "value": "2025-12-17"}


def test_encode_complex_type_time() -> None:
    t = dt.time(10, 30, 0)
    assert encode_complex_type(t) == {"__type__": "time", "value": "10:30:00"}


def test_encode_complex_type_timedelta() -> None:
    td = dt.timedelta(seconds=42)
    assert encode_complex_type(td) == {"__type__": "timedelta", "value": 42.0}


def test_encode_complex_type_decimal() -> None:
    assert encode_complex_type(Decimal("19.99")) == {"__type__": "decimal", "value": "19.99"}


def test_encode_complex_type_bytes() -> None:
    assert encode_complex_type(b"\x00\xff") == {"__type__": "bytes", "value": "00ff"}


def test_encode_complex_type_uuid() -> None:
    u = UUID("12345678-1234-5678-1234-567812345678")
    assert encode_complex_type(u) == {"__type__": "uuid", "value": str(u)}


def test_encode_complex_type_set_and_frozenset() -> None:
    result = encode_complex_type({1, 2})
    assert isinstance(result, dict) and result["__type__"] == "set"
    assert sorted(result["value"]) == [1, 2]
    result = encode_complex_type(frozenset({3}))
    assert isinstance(result, dict) and result["__type__"] == "set"
    assert result["value"] == [3]


def test_encode_complex_type_unsupported_returns_none() -> None:
    assert encode_complex_type(object()) is None


def test_decode_complex_type_passes_through_primitives() -> None:
    assert decode_complex_type(42) == 42
    assert decode_complex_type("text") == "text"


def test_decode_complex_type_recurses_into_lists() -> None:
    encoded = [{"__type__": "uuid", "value": "12345678-1234-5678-1234-567812345678"}, 7]
    decoded = decode_complex_type(encoded)
    assert isinstance(decoded[0], UUID)
    assert decoded[1] == 7


def test_decode_complex_type_passes_through_plain_dict() -> None:
    assert decode_complex_type({"x": 1, "y": 2}) == {"x": 1, "y": 2}


def test_decode_complex_type_unknown_marker_returns_dict() -> None:
    marker = {"__type__": "mystery", "value": "anything"}
    assert decode_complex_type(marker) == marker


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        ({"__type__": "datetime", "value": "2025-12-17T10:30:00"}, dt.datetime(2025, 12, 17, 10, 30, 0)),
        ({"__type__": "date", "value": "2025-12-17"}, dt.date(2025, 12, 17)),
        ({"__type__": "time", "value": "10:30:00"}, dt.time(10, 30, 0)),
        ({"__type__": "timedelta", "value": 42.0}, dt.timedelta(seconds=42)),
        ({"__type__": "decimal", "value": "19.99"}, Decimal("19.99")),
        ({"__type__": "bytes", "value": "00ff"}, b"\x00\xff"),
        (
            {"__type__": "uuid", "value": "12345678-1234-5678-1234-567812345678"},
            UUID("12345678-1234-5678-1234-567812345678"),
        ),
        ({"__type__": "set", "value": [1, 2]}, {1, 2}),
    ],
)
def test_decode_complex_type_each_typed_marker(marker: dict[str, Any], expected: Any) -> None:
    assert decode_complex_type(marker) == expected


def _import_attr(module_name: str, attr_name: str) -> Any:
    module = importlib.import_module(module_name)
    return getattr(module, attr_name)


@pytest.mark.parametrize(
    ("name", "new_module"),
    [
        ("BaseModel", "advanced_alchemy.typing"),
        ("PYDANTIC_INSTALLED", "advanced_alchemy.typing"),
        ("encode_json", "advanced_alchemy.utils.serialization"),
        ("decode_json", "advanced_alchemy.utils.serialization"),
        ("encode_complex_type", "advanced_alchemy.utils.serialization"),
        ("decode_complex_type", "advanced_alchemy.utils.serialization"),
        ("convert_datetime_to_gmt_iso", "advanced_alchemy.utils.serialization"),
        ("convert_date_to_iso", "advanced_alchemy.utils.serialization"),
    ],
)
def test_legacy_serialization_shim_emits_deprecation_warning(name: str, new_module: str) -> None:
    with pytest.warns(DeprecationWarning, match=rf"Use '{new_module}\.{name}' instead"):
        value = _import_attr("advanced_alchemy._serialization", name)

    canonical = getattr(importlib.import_module(new_module), name)
    assert value is canonical


def test_legacy_serialization_shim_unknown_attribute_raises() -> None:
    with pytest.raises(AttributeError, match="not_a_real_name"):
        _import_attr("advanced_alchemy._serialization", "not_a_real_name")


def test_legacy_serialization_shim_lists_renames_in_all() -> None:
    import advanced_alchemy._serialization as shim

    expected = {
        "BaseModel",
        "PYDANTIC_INSTALLED",
        "encode_json",
        "decode_json",
        "encode_complex_type",
        "decode_complex_type",
        "convert_datetime_to_gmt_iso",
        "convert_date_to_iso",
    }
    assert expected.issubset(set(shim.__all__))


@pytest.mark.parametrize(
    ("name", "new_module"),
    [
        ("ATTRS_INSTALLED", "advanced_alchemy.typing"),
        ("CATTRS_INSTALLED", "advanced_alchemy.typing"),
        ("LITESTAR_INSTALLED", "advanced_alchemy.typing"),
        ("MSGSPEC_INSTALLED", "advanced_alchemy.typing"),
        ("PYDANTIC_INSTALLED", "advanced_alchemy.typing"),
        ("SQLMODEL_INSTALLED", "advanced_alchemy.typing"),
        ("UNSET", "advanced_alchemy.typing"),
        ("BaseModel", "advanced_alchemy.typing"),
        ("Struct", "advanced_alchemy.typing"),
        ("TypeAdapter", "advanced_alchemy.typing"),
        ("UnsetType", "advanced_alchemy.typing"),
        ("FailFast", "advanced_alchemy.typing"),
        ("DTOData", "advanced_alchemy.typing"),
        ("T", "advanced_alchemy.typing"),
        ("schema_dump", "advanced_alchemy.utils.serialization"),
        ("ModelDictT", "advanced_alchemy.utils.serialization"),
        ("ModelDictListT", "advanced_alchemy.utils.serialization"),
        ("ModelDTOT", "advanced_alchemy.utils.serialization"),
        ("FilterTypeT", "advanced_alchemy.utils.serialization"),
        ("SupportedSchemaModel", "advanced_alchemy.utils.serialization"),
        ("is_attrs_instance", "advanced_alchemy.utils.serialization"),
        ("is_dto_data", "advanced_alchemy.utils.serialization"),
        ("is_msgspec_struct", "advanced_alchemy.utils.serialization"),
        ("is_pydantic_model", "advanced_alchemy.utils.serialization"),
        ("is_schema", "advanced_alchemy.utils.serialization"),
        ("is_dict", "advanced_alchemy.utils.serialization"),
        ("get_type_adapter", "advanced_alchemy.utils.serialization"),
        ("structure", "advanced_alchemy.utils.serialization"),
        ("unstructure", "advanced_alchemy.utils.serialization"),
        ("fields", "advanced_alchemy.utils.serialization"),
        ("asdict", "advanced_alchemy.utils.serialization"),
        ("has", "advanced_alchemy.utils.serialization"),
    ],
)
def test_legacy_service_typing_shim_emits_deprecation_warning(name: str, new_module: str) -> None:
    with pytest.warns(DeprecationWarning, match=rf"Use '{new_module}\.{name}' instead"):
        value = _import_attr("advanced_alchemy.service.typing", name)

    canonical = getattr(importlib.import_module(new_module), name)
    assert value is canonical


def test_typing_dict_protocol_emits_deprecation_warning() -> None:
    with pytest.warns(DeprecationWarning, match=r"DictProtocol.*1\.11\.0.*removed in 2\.0\.0"):
        value = _import_attr("advanced_alchemy.typing", "DictProtocol")

    assert value is _import_attr("advanced_alchemy.typing", "_DictProtocol")


def test_typing_canonical_exports_do_not_emit_deprecation_warning() -> None:
    typing_module = importlib.import_module("advanced_alchemy.typing")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert getattr(typing_module, "PYDANTIC_INSTALLED") is PYDANTIC_INSTALLED


def test_legacy_service_typing_dict_protocol_remains_compatible() -> None:
    with pytest.warns(DeprecationWarning, match="DictProtocol"):
        value = _import_attr("advanced_alchemy.service.typing", "DictProtocol")

    assert value is _import_attr("advanced_alchemy.typing", "_DictProtocol")


def test_legacy_service_typing_shim_unknown_attribute_raises() -> None:
    with pytest.raises(AttributeError, match="not_a_real_name"):
        _import_attr("advanced_alchemy.service.typing", "not_a_real_name")


def test_legacy_service_typing_shim_keeps_pydantic_use_failfast() -> None:
    import advanced_alchemy.service.typing as shim

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert shim.PYDANTIC_USE_FAILFAST is False


@pytest.mark.skipif(not NUMPY_INSTALLED, reason="numpy not installed")
def test_numpy_support() -> None:
    import numpy as np

    data = {"array": np.array([1, 2, 3]), "int": np.int64(42)}
    assert encode_json(data) == '{"array":[1,2,3],"int":42}'


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="pydantic not installed")
def test_pydantic_support() -> None:
    from pydantic import BaseModel

    class MyModel(BaseModel):
        name: str
        age: int

    assert encode_json({"model": MyModel(name="test", age=25)}) == '{"model":{"name":"test","age":25}}'


@pytest.mark.skipif(not PYDANTIC_INSTALLED, reason="pydantic not installed")
def test_get_type_adapter_guards_failfast_for_models_and_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    from collections.abc import Sequence

    from pydantic import BaseModel, ValidationError

    from advanced_alchemy.utils.serialization import get_type_adapter

    class ItemModel(BaseModel):
        name: str
        count: int

    invalid_items = [{"name": "bad", "count": "bad"}, {"name": "bad2", "count": "bad2"}]

    with pytest.raises(ValidationError) as exc_info:
        get_type_adapter(list[ItemModel]).validate_python(invalid_items)
    assert exc_info.value.error_count() == 2

    monkeypatch.setattr(serialization, "PYDANTIC_USE_FAILFAST", True)
    model_adapter = get_type_adapter(ItemModel)
    sequence_adapter = get_type_adapter(Sequence[ItemModel])
    assert model_adapter.validate_python({"name": "a", "count": 1}) == ItemModel(name="a", count=1)
    assert sequence_adapter.validate_python([{"name": "a", "count": 1}]) == [ItemModel(name="a", count=1)]
    with pytest.raises(ValidationError) as exc_info:
        get_type_adapter(list[ItemModel]).validate_python(invalid_items)
    assert exc_info.value.error_count() == 1


@pytest.mark.parametrize(
    "symbol",
    [
        "DecodeError",
        "ValidationError",
        "is_struct",
        "is_struct_type",
        "msgspec_fields",
        "NODEFAULT",
    ],
)
def test_typing_exposes_msgspec_shims(symbol: str) -> None:
    """Verify public typing module exposes the optional msgspec shims."""
    assert symbol in aa_typing.__all__
    assert hasattr(aa_typing, symbol)
    if MSGSPEC_INSTALLED:
        import msgspec
        import msgspec.structs

        expected: dict[str, Any] = {
            "DecodeError": msgspec.DecodeError,
            "ValidationError": msgspec.ValidationError,
            "msgspec_fields": msgspec.structs.fields,
            "NODEFAULT": msgspec.NODEFAULT,
        }
        try:
            from msgspec.inspect import is_struct as real_is_struct
            from msgspec.inspect import is_struct_type as real_is_struct_type
        except ImportError:
            if symbol in {"is_struct", "is_struct_type"}:

                class _Sample(msgspec.Struct):
                    name: str

                sample = _Sample(name="ok")
                assert aa_typing.is_struct(sample) is True
                assert aa_typing.is_struct(_Sample) is False
                assert aa_typing.is_struct_type(_Sample) is True
                assert aa_typing.is_struct_type(object) is False
                return
        else:
            expected["is_struct"] = real_is_struct
            expected["is_struct_type"] = real_is_struct_type
        assert getattr(aa_typing, symbol) is expected[symbol]


def test_typing_msgspec_stub_fallbacks() -> None:
    """Verify fallback msgspec stub helpers match expected defaults."""
    assert issubclass(aa_typing._ValidationStubError, aa_typing._DecodeStubError)
    assert aa_typing._msgspec_fields_stub(aa_typing.StructLike) == ()
    assert aa_typing._is_struct_stub(aa_typing.StructLike()) is True
    assert aa_typing._is_struct_stub(aa_typing.StructLike) is False
    assert aa_typing._is_struct_type_stub(aa_typing.StructLike) is True
    assert aa_typing._is_struct_type_stub(object) is False


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_is_msgspec_struct_narrows_instances_only() -> None:
    """Verify is_msgspec_struct accepts struct instances and rejects classes and non-structs."""
    import msgspec
    from typing_extensions import assert_type

    class SampleStruct(msgspec.Struct):
        name: str

    instance = SampleStruct(name="ok")
    candidate: object = instance
    if serialization.is_msgspec_struct(candidate):
        assert_type(candidate, msgspec.Struct)
    assert serialization.is_msgspec_struct(instance) is True
    assert serialization.is_msgspec_struct(SampleStruct) is False
    assert serialization.is_msgspec_struct({"name": "ok"}) is False
    assert serialization.is_msgspec_struct_with_field(instance, "name") is True
    assert serialization.is_msgspec_struct_without_field(instance, "missing") is True


def test_is_dataclass_checks_class_and_avoids_instance_getattr() -> None:
    """Verify is_dataclass checks the class rather than triggering instance __getattr__."""

    @dataclass
    class SampleDataclass:
        value: int

    accessed: list[str] = []

    class TrackingProxy:
        def __getattr__(self, name: str) -> Any:
            accessed.append(name)
            if name == "__dataclass_fields__":
                return {"fake": object()}
            raise AttributeError(name)

    proxy = TrackingProxy()
    assert serialization.is_dataclass(SampleDataclass) is True
    assert serialization.is_dataclass(SampleDataclass(value=1)) is True
    assert serialization.is_dataclass(proxy) is False
    assert accessed == []


def test_get_serializer_bounded_lru_eviction(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify get_serializer bounds cache size, refreshes recency on hits, and bypasses unhashable encoders."""
    monkeypatch.setattr(serialization, "_serializer_cache", OrderedDict())
    max_size = serialization._SERIALIZER_CACHE_MAX_SIZE

    encoders_list: list[TypeEncodersMap] = []
    created_serializers: list[JSONSerializer] = []
    for _ in range(max_size + 10):

        class _DynamicType:
            pass

        def _encoder(val: Any) -> str:
            return str(val)

        encoders_list.append({_DynamicType: _encoder})
        created_serializers.append(get_serializer(encoders_list[-1]))

    assert len(serialization._serializer_cache) == max_size
    assert get_serializer(encoders_list[0]) is not created_serializers[0]

    oldest_retained_encoders = encoders_list[-max_size + 1]
    next_oldest_encoders = encoders_list[-max_size + 2]
    retained = get_serializer(oldest_retained_encoders)

    class _ExtraType:
        pass

    get_serializer({_ExtraType: str})

    assert len(serialization._serializer_cache) == max_size
    assert get_serializer(oldest_retained_encoders) is retained
    assert get_serializer(next_oldest_encoders) is not created_serializers[-max_size + 2]

    class _UnhashableCallable:
        __hash__ = None  # type: ignore[assignment]

        def __call__(self, val: Any) -> str:
            return f"custom:{val}"

    class _TargetType:
        pass

    unhashable_encoders: TypeEncodersMap = {_TargetType: _UnhashableCallable()}
    s1 = get_serializer(unhashable_encoders)
    s2 = get_serializer(unhashable_encoders)
    assert s1 is not s2
    assert json.loads(s1.encode({"v": _TargetType()}))["v"].startswith("custom:")


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
@pytest.mark.parametrize(
    ("type_encoders", "payload", "expected"),
    [
        (
            {dt.timedelta: lambda v: int(v.total_seconds())},
            {"d": dt.timedelta(seconds=5)},
            {"d": 5},
        ),
        (
            {UUID: lambda v: f"uuid:{v.hex}"},
            {"u": UUID("12345678-1234-5678-1234-567812345678")},
            {"u": "uuid:12345678123456781234567812345678"},
        ),
        (
            {dt.datetime: lambda v: v.strftime("%Y/%m/%d")},
            {"ts": dt.datetime(2025, 1, 2, tzinfo=dt.timezone.utc)},
            {"ts": "2025/01/02"},
        ),
        (
            {bytes: lambda v: f"hex:{v.hex()}"},
            {"b": b"\x01\x02"},
            {"b": "hex:0102"},
        ),
        (
            {Decimal: lambda v: f"dec:{v}"},
            {"n": Decimal("3.50")},
            {"n": "dec:3.50"},
        ),
    ],
)
def test_msgspec_serializer_custom_encoders_override_native_types(
    type_encoders: TypeEncodersMap,
    payload: dict[str, Any],
    expected: dict[str, Any],
) -> None:
    """Verify MsgspecSerializer applies custom encoders even for msgspec-native types."""
    serializer = MsgspecSerializer(type_encoders=type_encoders)
    assert json.loads(serializer.encode(payload)) == expected


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_serializer_skips_prewalk_for_custom_types_and_handles_native_subclasses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify pre-walk is skipped for non-native types and enabled for Raw, dataclass, Struct, attrs, and subclasses."""
    import msgspec

    class PlainBase:
        x: int

    @dataclass
    class ChildDataclass(PlainBase):
        x: int

    class LocalStruct(msgspec.Struct):
        x: int

    assert json.loads(
        MsgspecSerializer(type_encoders={PlainBase: lambda v: f"base:{v.x}"}).encode({"c": ChildDataclass(x=7)})
    ) == {"c": "base:7"}
    assert json.loads(
        MsgspecSerializer(type_encoders={LocalStruct: lambda v: v.x * 2}).encode({"s": LocalStruct(x=3)})
    ) == {"s": 6}
    assert json.loads(
        MsgspecSerializer(type_encoders={msgspec.Raw: lambda _v: "overridden"}).encode({"r": msgspec.Raw(b"123")})
    ) == {"r": "overridden"}

    if ATTRS_INSTALLED:
        import attr

        @attr.define
        class LocalAttrs:
            x: int

        assert json.loads(
            MsgspecSerializer(type_encoders={LocalAttrs: lambda v: v.x + 1}).encode({"a": LocalAttrs(x=4)})
        ) == {"a": 5}

    serializer = MsgspecSerializer(type_encoders={CustomType: lambda v: v.value})

    def _fail_prewalk(_self: Any, _: Any) -> Any:
        raise AssertionError("_apply_custom_type_encoders should not be called")

    monkeypatch.setattr(MsgspecSerializer, "_apply_custom_type_encoders", _fail_prewalk)
    assert serializer.encode({"item": CustomType("ok")}) == '{"item":"ok"}'


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_serializer_preserves_precedence_mappings_and_decimal_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify user base-class encoders, non-dict mappings, Decimal keys, and non-retried TypeErrors."""
    from collections import ChainMap
    from pathlib import PurePath
    from types import MappingProxyType

    import msgspec.json

    captured_kwargs: list[dict[str, Any]] = []
    original_encoder = msgspec.json.Encoder

    def _recording_encoder(**kwargs: Any) -> Any:
        captured_kwargs.append(kwargs)
        return original_encoder(**kwargs)

    monkeypatch.setattr(msgspec.json, "Encoder", _recording_encoder)
    decimal_serializer = MsgspecSerializer(type_encoders={Decimal: float})
    assert "decimal_format" not in captured_kwargs[-1]
    assert json.loads(decimal_serializer.encode({"d": Decimal("1.5")})) == {"d": 1.5}
    encoded_decimal_key = decimal_serializer.encode({Decimal("1.5"): 1})
    assert json.loads(encoded_decimal_key) == {"1.5": 1}

    monkeypatch.undo()
    custom_serializer = MsgspecSerializer(type_encoders={CustomType: lambda v: v.value})
    assert json.loads(custom_serializer.encode({"m": MappingProxyType({"a": 1, "c": CustomType("ok")})})) == {
        "m": {"a": 1, "c": "ok"}
    }
    assert json.loads(custom_serializer.encode({"m": ChainMap({"a": 1}, {"b": 2})})) == {"m": {"a": 1, "b": 2}}

    path_serializer = MsgspecSerializer(type_encoders={PurePath: lambda p: p.as_uri()})
    assert json.loads(path_serializer.encode(Path("/tmp/x"))) == "file:///tmp/x"

    calls = 0

    def _failing_encoder(_value: CustomType) -> str:
        nonlocal calls
        calls += 1
        msg = "boom"
        raise TypeError(msg)

    with pytest.raises(TypeError, match="boom"):
        MsgspecSerializer(type_encoders={CustomType: _failing_encoder}).encode(CustomType("x"))
    assert calls == 1


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_msgspec_serializer_custom_mapping_keys_mixins_and_late_subclasses() -> None:
    """Verify MsgspecSerializer handles custom dict keys, multiple-inheritance mixins, and late native subclasses."""

    class KeyMixin:
        pass

    class TaggedStatus(KeyMixin, Enum):
        READY = "ready"

    class TaggedInt(KeyMixin, int):
        pass

    class LateBase:
        def __init__(self, value: int) -> None:
            self.value = value

    assert json.loads(
        MsgspecSerializer(type_encoders={CustomType: lambda v: f"key:{v.value}"}).encode({CustomType("k"): 1})
    ) == {"key:k": 1}
    assert json.loads(MsgspecSerializer(type_encoders={Path: lambda v: v.as_posix()}).encode({Path("/tmp/a"): 1})) == {
        "/tmp/a": 1
    }
    assert json.loads(MsgspecSerializer(type_encoders={Decimal: lambda v: f"dec:{v}"}).encode({Decimal("1.5"): 1})) == {
        "dec:1.5": 1
    }
    assert json.loads(
        MsgspecSerializer(type_encoders={KeyMixin: lambda v: f"enum:{v.value}"}).encode({"s": TaggedStatus.READY})
    ) == {"s": "enum:ready"}
    assert json.loads(
        MsgspecSerializer(type_encoders={KeyMixin: lambda v: f"int:{int(v)}"}).encode({"n": TaggedInt(9)})
    ) == {"n": "int:9"}

    late_serializer = MsgspecSerializer(type_encoders={LateBase: lambda v: f"late:{v.value}"})

    @dataclass
    class LateDataclassChild(LateBase):
        value: int

    assert json.loads(late_serializer.encode({"late": LateDataclassChild(value=12)})) == {"late": "late:12"}


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_schema_dump_msgspec_struct_default_factory_and_nested() -> None:
    """Verify _dump_msgspec_struct handles default_factory fields, fast path, and nested exclusions."""
    import msgspec

    class ChildStruct(msgspec.Struct):
        label: str
        note: Any = None
        marker: Any = msgspec.UNSET

    class ParentStruct(msgspec.Struct):
        name: str
        tags: list[str] = msgspec.field(default_factory=list)
        count: int = 0
        child: Any = None
        extra: Any = msgspec.UNSET

    defaulted = ParentStruct(name="Ada", child=ChildStruct(label="inner"))
    assert schema_dump(
        defaulted,
        config=SchemaDumpConfig(
            exclude_unset=False, exclude_sentinels=False, exclude_none=False, exclude_defaults=False
        ),
    ) == {
        "name": "Ada",
        "tags": [],
        "count": 0,
        "child": ChildStruct(label="inner"),
        "extra": msgspec.UNSET,
    }
    assert schema_dump(defaulted, config=SchemaDumpConfig(exclude_none=True, exclude_sentinels=True)) == {
        "name": "Ada",
        "tags": [],
        "count": 0,
        "child": ChildStruct(label="inner"),
    }
    assert schema_dump(defaulted, config=SchemaDumpConfig(exclude_defaults=True, exclude_none=True)) == {
        "name": "Ada",
        "child": ChildStruct(label="inner"),
    }

    populated = ParentStruct(name="Ada", tags=["sql"], count=3, child=ChildStruct(label="inner", note="ok"))
    assert schema_dump(populated, config=SchemaDumpConfig(exclude_defaults=True)) == {
        "name": "Ada",
        "tags": ["sql"],
        "count": 3,
        "child": ChildStruct(label="inner", note="ok"),
    }


@pytest.mark.skipif(not MSGSPEC_INSTALLED, reason="msgspec not installed")
def test_schema_dump_msgspec_struct_preserves_nested_metadata_and_cycles() -> None:
    """Verify schema_dump keeps nested Struct metadata (tag/rename) and handles cycles without recursing."""
    import msgspec

    class _Inner(msgspec.Struct, tag="a", rename="camel"):
        first_name: str

    class _Outer(msgspec.Struct):
        payload: _Inner

    class _Node(msgspec.Struct):
        value: int
        nxt: Any = None

    outer = _Outer(payload=_Inner(first_name="Ada"))
    assert json.loads(encode_json(schema_dump(outer))) == {"payload": {"type": "a", "firstName": "Ada"}}

    node = _Node(value=1)
    node.nxt = node
    dumped = schema_dump(node)
    assert dumped["value"] == 1
    assert dumped["nxt"] is node


def test_decode_complex_type_ignores_unhashable_type_marker() -> None:
    """Verify decode_complex_type returns dicts unchanged when __type__ is not a string."""
    payload = {"__type__": ["a"], "value": 1}
    assert decode_complex_type(payload) == payload
    assert decode_complex_type({"nested": payload}) == {"nested": payload}


def test_bare_import_defers_optional_dependencies_and_subpackages() -> None:
    """Verify package and subpackage imports do not eagerly load optional dependencies or heavy modules."""
    script = """
import importlib.util
import sys
import advanced_alchemy
import advanced_alchemy._typing as aa_legacy_typing
import advanced_alchemy.typing as aa_typing
import advanced_alchemy.utils.serialization as aa_ser

forbidden_deps = (
    "litestar",
    "sqlmodel",
    "numpy",
    "uvloop",
    "pydantic",
    "attrs",
    "cattrs",
    "uuid_utils",
    "msgspec",
    "orjson",
)
loaded_deps = [name for name in forbidden_deps if name in sys.modules]
assert not loaded_deps, f"Unexpected eager dependency imports: {loaded_deps}"

deferred_subpackages = (
    "advanced_alchemy.repository",
    "advanced_alchemy.service",
    "advanced_alchemy.alembic",
    "advanced_alchemy.cli",
    "advanced_alchemy.extensions.fastapi.cli",
)
loaded_subpackages = [name for name in deferred_subpackages if name in sys.modules]
assert not loaded_subpackages, f"Unexpected eager subpackage imports: {loaded_subpackages}"

assert set(advanced_alchemy.__all__).issubset(set(dir(advanced_alchemy)))
assert set(aa_typing.__all__).issubset(set(dir(aa_typing)))
assert set(aa_legacy_typing.__all__).issubset(set(dir(aa_legacy_typing)))
assert set(aa_ser.__all__).issubset(set(dir(aa_ser)))
assert aa_legacy_typing.DictProtocol is aa_typing._DictProtocol
assert aa_legacy_typing.Empty is aa_legacy_typing.EmptyEnum.EMPTY
assert callable(advanced_alchemy.encode_json)
assert advanced_alchemy.typing is aa_typing
assert advanced_alchemy._typing is aa_legacy_typing
assert advanced_alchemy.utils.serialization is aa_ser
for alias in (
    "UUIDUtilsStub",
    "DecodeStubError",
    "ValidationStubError",
    "NODEFAULT_STUB",
    "NoDefaultStubEnum",
    "is_struct_stub",
    "is_struct_type_stub",
    "msgspec_fields_stub",
):
    assert hasattr(aa_legacy_typing, alias), f"Missing _typing alias: {alias}"

import advanced_alchemy.repository as aa_repo
import advanced_alchemy.service as aa_service

assert advanced_alchemy.repository is aa_repo
assert aa_repo is not None
assert aa_service is not None
for deferred_dep in ("numpy", "pydantic", "attrs", "msgspec", "uvloop"):
    assert deferred_dep not in sys.modules, f"Unexpected eager dep on repo/service import: {deferred_dep}"

if importlib.util.find_spec("fastapi") is not None:
    import advanced_alchemy.extensions.fastapi as aa_fastapi

    assert "advanced_alchemy.extensions.fastapi.cli" not in sys.modules
    assert set(aa_fastapi.__all__).issubset(set(dir(aa_fastapi)))
    assert aa_fastapi.SQLAlchemyAsyncConfig.__name__ == "SQLAlchemyAsyncConfig"
    assert aa_fastapi.config.SQLAlchemyAsyncConfig is aa_fastapi.SQLAlchemyAsyncConfig
    assert aa_fastapi.extension.AdvancedAlchemy is aa_fastapi.AdvancedAlchemy
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_lazy_runtime_encoder_sync_after_serializer_init() -> None:
    """Verify serializers pick up numpy and pydantic encoders imported after initialization."""
    script = """
import importlib.util
import json
import sys
import threading
from advanced_alchemy.utils.serialization import (
    DEFAULT_TYPE_ENCODERS,
    encode_json,
    get_serializer,
    is_msgspec_struct,
    is_pydantic_model,
)

serializer = get_serializer()
assert "numpy" not in sys.modules
assert "pydantic" not in sys.modules

sys.modules["numpy"] = None
sys.modules["pydantic"] = None
sys.modules["msgspec"] = None
assert is_pydantic_model(object()) is False
assert is_msgspec_struct(object()) is False
assert json.loads(serializer.encode({"ok": True})) == {"ok": True}
sys.modules.pop("numpy", None)
sys.modules.pop("pydantic", None)
sys.modules.pop("msgspec", None)

if importlib.util.find_spec("numpy") is not None:
    import numpy as np

    errors = []

    def _encode_numpy() -> None:
        try:
            for _ in range(25):
                assert json.loads(serializer.encode({"arr": np.array([1, 2])})) == {"arr": [1, 2]}
                assert json.loads(encode_json({"flag": np.bool_(True)})) == {"flag": True}
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_encode_numpy) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert not errors, errors
    assert np.ndarray in DEFAULT_TYPE_ENCODERS

if importlib.util.find_spec("pydantic") is not None:
    from pydantic import BaseModel

    class SampleModel(BaseModel):
        name: str

    assert json.loads(serializer.encode({"item": SampleModel(name="ok")})) == {"item": {"name": "ok"}}
    assert json.loads(encode_json({"item": SampleModel(name="ok")})) == {"item": {"name": "ok"}}
    assert BaseModel in DEFAULT_TYPE_ENCODERS
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_default_type_encoders_sync_when_optional_deps_preloaded() -> None:
    """Verify DEFAULT_TYPE_ENCODERS registers pre-imported optional libraries at import time."""
    script = """
import importlib.util

has_pydantic = importlib.util.find_spec("pydantic") is not None
has_numpy = importlib.util.find_spec("numpy") is not None
if has_pydantic:
    from pydantic import BaseModel
if has_numpy:
    import numpy as np

from advanced_alchemy.utils.serialization import DEFAULT_TYPE_ENCODERS

if has_pydantic:
    assert BaseModel in DEFAULT_TYPE_ENCODERS
if has_numpy:
    assert np.ndarray in DEFAULT_TYPE_ENCODERS
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_default_type_encoders_and_registry_map_sync_on_unpack_and_late_import() -> None:
    """Verify unpacking DEFAULT_TYPE_ENCODERS and reading orm_registry.type_annotation_map include optional types."""
    script = """
import importlib.util
from advanced_alchemy.base import create_registry
from advanced_alchemy.utils.serialization import DEFAULT_TYPE_ENCODERS

has_pydantic = importlib.util.find_spec("pydantic") is not None
has_numpy = importlib.util.find_spec("numpy") is not None

reg = create_registry()
if has_pydantic:
    from pydantic import BaseModel, EmailStr

    assert EmailStr in reg.type_annotation_map
    assert BaseModel in {**DEFAULT_TYPE_ENCODERS}
if has_numpy:
    import numpy as np

    assert np.ndarray in {**DEFAULT_TYPE_ENCODERS}
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_get_serializer_keys_cache_by_callable_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify bounded serializer cache separates equal callables with distinct compare=False state."""
    monkeypatch.setattr(serialization, "_serializer_cache", OrderedDict())

    @dataclass(frozen=True)
    class _PrefixEncoder:
        tag: str
        prefix: str = field(compare=False)

        def __call__(self, value: CustomType) -> str:
            return f"{self.prefix}{value.value}"

    first = _PrefixEncoder(tag="shared", prefix="first:")
    second = _PrefixEncoder(tag="shared", prefix="second:")

    assert first == second
    assert hash(first) == hash(second)

    s1 = get_serializer({CustomType: first})
    s2 = get_serializer({CustomType: second})

    assert s1 is not s2
    assert get_serializer({CustomType: first}) is s1
    assert get_serializer({CustomType: second}) is s2
    assert decode_json(s1.encode({"v": CustomType("ok")})) == {"v": "first:ok"}
    assert decode_json(s2.encode({"v": CustomType("ok")})) == {"v": "second:ok"}


@pytest.mark.parametrize(
    "guard_name",
    [
        "is_msgspec_struct",
        "is_msgspec_struct_with_field",
        "is_msgspec_struct_without_field",
    ],
)
def test_msgspec_struct_guard_annotations_resolve_in_fresh_interpreter(guard_name: str) -> None:
    """Verify all three msgspec guard annotations resolve via aa_typing.Struct in a fresh interpreter."""
    script = f"""
import typing
import advanced_alchemy.typing as aa_typing
import advanced_alchemy.utils.serialization as serialization

hints = typing.get_type_hints(getattr(serialization, {guard_name!r}))
assert typing.get_args(hints["return"]) == (aa_typing.Struct,)
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_schema_dump_sqlalchemy_row_returns_mapping_dict() -> None:
    """Verify ``schema_dump`` converts a SQLAlchemy ``Row`` into a plain dictionary."""
    engine = create_engine("sqlite:///:memory:")
    metadata = MetaData()
    table = Table(
        "dump_row_items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("title", String(100), nullable=False),
    )
    metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            conn.execute(table.insert(), [{"id": 1, "title": "first"}])
            row = conn.execute(select(table.c.id, table.c.title)).one()
            dumped = schema_dump(row)
        assert type(dumped) is dict
        assert dumped == {"id": 1, "title": "first"}
    finally:
        engine.dispose()

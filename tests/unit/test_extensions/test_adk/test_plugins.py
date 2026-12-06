import sys
from pathlib import Path
from typing import Annotated, Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

if sys.version_info < (3, 10):
    pytest.skip("google-adk v2 requires Python 3.10+", allow_module_level=True)

from advanced_alchemy.extensions.adk import ADKAsyncSessionService, ADKServiceConfig, StaleSessionError
from advanced_alchemy.extensions.adk.service import ADKSyncSessionService
from tests.unit.test_extensions.test_adk.fixtures import SESSION_MODEL_CONFIG, SampleADKMemory, metadata


def test_service_config_resolves_optional_service_models() -> None:
    def embed_text(text: str) -> list[float]:
        return [float(len(text))]

    config = ADKServiceConfig(
        session_model_config=SESSION_MODEL_CONFIG,
        memory_model=SampleADKMemory,
        memory_embedding_provider=embed_text,
        use_vector_memory=False,
        vector_distance_metric="l2",
    )

    assert config.resolved_artifact_model is SESSION_MODEL_CONFIG.artifact_model
    assert config.resolved_session_model_config.artifact_model is SESSION_MODEL_CONFIG.artifact_model
    assert config.memory_model is SampleADKMemory
    service = config.create_async_memory_service(AsyncSession())
    assert service.embedding_provider is embed_text
    assert service.use_vector is False
    assert service.vector_distance_metric == "l2"


def test_litestar_plugin_end_to_end_with_sqlalchemy_plugin(tmp_path: Path) -> None:
    from litestar import Litestar, get
    from litestar.testing import TestClient

    from advanced_alchemy.extensions.adk.plugins.litestar import ADKPlugin
    from advanced_alchemy.extensions.litestar import SQLAlchemyAsyncConfig, SQLAlchemyInitPlugin

    plugin = ADKPlugin(ADKServiceConfig(session_model_config=SESSION_MODEL_CONFIG, memory_model=SampleADKMemory))
    assert not hasattr(plugin, "__dict__")
    assert hasattr(plugin, "__slots__")

    @get("/sessions")
    async def create_adk_session(adk_session_service: ADKAsyncSessionService) -> dict[str, Any]:
        session = await adk_session_service.create_session(app_name="app", user_id="u1", session_id="litestar-1")
        return {"id": session.id, "service": type(adk_session_service).__name__}

    @get("/stale")
    async def stale_route() -> None:
        raise StaleSessionError("stale")

    sa_config = SQLAlchemyAsyncConfig(
        connection_string=f"sqlite+aiosqlite:///{tmp_path / 'litestar-adk.db'}",
        metadata=metadata,
        create_all=True,
    )
    app = Litestar(
        route_handlers=[create_adk_session, stale_route],
        plugins=[SQLAlchemyInitPlugin(config=sa_config), plugin],
    )
    with TestClient(app=app) as client:
        response = client.get("/sessions")
        assert response.status_code == 200
        assert response.json() == {"id": "litestar-1", "service": "ADKAsyncSessionService"}
        stale_response = client.get("/stale")
        assert stale_response.status_code == 409
        assert stale_response.json()["error"] == "stale_session"


def test_fastapi_setup_end_to_end_with_advanced_alchemy(tmp_path: Path) -> None:
    fastapi = pytest.importorskip("fastapi")
    testclient = pytest.importorskip("fastapi.testclient")
    from fastapi import Depends

    from advanced_alchemy.extensions.adk.plugins.fastapi import setup_adk
    from advanced_alchemy.extensions.fastapi import AdvancedAlchemy, SQLAlchemyAsyncConfig

    app = fastapi.FastAPI()
    alchemy = AdvancedAlchemy(
        config=SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{tmp_path / 'fastapi-adk.db'}",
            metadata=metadata,
            create_all=True,
        ),
        app=app,
    )
    adk = setup_adk(app, config=ADKServiceConfig(session_model_config=SESSION_MODEL_CONFIG))

    @app.get("/service")
    async def get_service(
        service: Annotated[
            ADKAsyncSessionService,
            Depends(adk.provide_session_service(alchemy.provide_async_session())),
        ],
    ) -> dict[str, str]:
        created = await service.create_session(app_name="app", user_id="u1", session_id="fastapi-1")
        return {"id": created.id, "service": type(service).__name__}

    @app.get("/stale")
    async def get_stale() -> None:
        raise StaleSessionError("stale")

    with testclient.TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/service").json() == {"id": "fastapi-1", "service": "ADKAsyncSessionService"}
        response = client.get("/stale")
        assert response.status_code == 409
        assert response.json()["error"] == "stale_session"


def test_flask_extension_end_to_end_with_advanced_alchemy(tmp_path: Path) -> None:
    flask = pytest.importorskip("flask")

    from advanced_alchemy.extensions.adk.plugins.flask import ADKFlaskExtension
    from advanced_alchemy.extensions.flask import AdvancedAlchemy, SQLAlchemySyncConfig

    app = flask.Flask(__name__)
    AdvancedAlchemy(
        SQLAlchemySyncConfig(
            connection_string=f"sqlite:///{tmp_path / 'flask-adk.db'}",
            metadata=metadata,
            create_all=True,
        ),
        app=app,
    )
    extension = ADKFlaskExtension(ADKServiceConfig(session_model_config=SESSION_MODEL_CONFIG), app=app)

    assert app.extensions["advanced_alchemy_adk"] is extension

    @app.route("/sessions")
    def create_session() -> dict[str, str]:
        service = extension.get_adk_session_service()
        assert isinstance(service, ADKSyncSessionService)
        assert extension.get_adk_session_service() is service
        created = service.create_session(app_name="app", user_id="u1", session_id="flask-1")
        return {"id": created.id, "service": type(service).__name__}

    @app.route("/stale")
    def stale() -> None:
        raise StaleSessionError("stale")

    client = app.test_client()
    response = client.get("/sessions")
    assert response.status_code == 200
    assert response.json == {"id": "flask-1", "service": "ADKSyncSessionService"}
    stale_response = client.get("/stale")
    assert stale_response.status_code == 409
    assert stale_response.json["error"] == "stale_session"


def test_starlette_extension_end_to_end_with_real_advanced_alchemy(tmp_path: Path) -> None:
    starlette = pytest.importorskip("starlette.applications")
    responses = pytest.importorskip("starlette.responses")
    routing = pytest.importorskip("starlette.routing")
    testclient = pytest.importorskip("starlette.testclient")

    from advanced_alchemy.extensions.adk.plugins.starlette import setup_adk
    from advanced_alchemy.extensions.starlette import AdvancedAlchemy, SQLAlchemyAsyncConfig

    app = starlette.Starlette()
    alchemy = AdvancedAlchemy(
        config=SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{tmp_path / 'starlette-adk.db'}",
            metadata=metadata,
            create_all=True,
        ),
        app=app,
    )
    adk = setup_adk(
        app,
        config=ADKServiceConfig(session_model_config=SESSION_MODEL_CONFIG, memory_model=SampleADKMemory),
        alchemy=alchemy,
    )

    async def service_route(request: Any) -> Any:
        service = adk.get_adk_session_service(request)
        assert adk.get_adk_session_service(request) is service
        created = await service.create_session(app_name="app", user_id="u1", session_id="starlette-1")
        return responses.JSONResponse({"id": created.id, "service": type(service).__name__})

    async def health_route(request: Any) -> Any:
        has_session = hasattr(request.state, "db_session")
        return responses.JSONResponse({"ok": True, "has_session": has_session})

    async def stale_route(request: Any) -> None:
        raise StaleSessionError("stale")

    app.router.routes.extend(
        [
            routing.Route("/service", service_route),
            routing.Route("/health", health_route),
            routing.Route("/stale", stale_route),
        ],
    )

    with testclient.TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health").json() == {"ok": True, "has_session": False}
        assert client.get("/service").json() == {"id": "starlette-1", "service": "ADKAsyncSessionService"}
        response = client.get("/stale")
        assert response.status_code == 409
        assert response.json()["error"] == "stale_session"


def test_sanic_extension_end_to_end_with_real_advanced_alchemy(tmp_path: Path) -> None:
    sanic = pytest.importorskip("sanic")
    pytest.importorskip("sanic_ext")
    pytest.importorskip("sanic_testing")

    from advanced_alchemy.extensions.adk.plugins.sanic import ADKSanicExtension
    from advanced_alchemy.extensions.sanic import AdvancedAlchemy, SQLAlchemyAsyncConfig

    app = sanic.Sanic("test_adk_sanic_e2e")
    alchemy = AdvancedAlchemy(
        sqlalchemy_config=SQLAlchemyAsyncConfig(
            connection_string=f"sqlite+aiosqlite:///{tmp_path / 'sanic-adk.db'}",
            metadata=metadata,
            create_all=True,
        ),
        sanic_app=app,
    )
    adk = ADKSanicExtension(
        config=ADKServiceConfig(session_model_config=SESSION_MODEL_CONFIG, memory_model=SampleADKMemory),
        sanic_app=app,
        alchemy=alchemy,
    )

    @app.get("/service")
    async def service_route(request: Any) -> Any:
        service = adk.get_adk_session_service(request)
        assert isinstance(service, ADKAsyncSessionService)
        assert adk.get_adk_session_service(request) is service
        created = await service.create_session(app_name="app", user_id="u1", session_id="sanic-1")
        return sanic.json({"id": created.id, "service": type(service).__name__})

    @app.get("/health")
    async def health_route(request: Any) -> Any:
        return sanic.json({"ok": True, "has_service": hasattr(request.ctx, "adk_session_service")})

    @app.get("/stale")
    async def stale_route(request: Any) -> None:
        raise StaleSessionError("stale")

    _, health_response = app.test_client.get("/health")
    assert health_response.status == 200
    assert health_response.json == {"ok": True, "has_service": False}

    _, service_response = app.test_client.get("/service")
    assert service_response.status == 200
    assert service_response.json == {"id": "sanic-1", "service": "ADKAsyncSessionService"}

    _, stale_response = app.test_client.get("/stale")
    assert stale_response.status == 409
    assert stale_response.json["error"] == "stale_session"

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def test_blank_optional_openai_keys_are_treated_as_not_configured(tmp_path: Path) -> None:
    from app.config import Settings

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        openai_api_key="",
        openai_admin_key="   ",
    )

    assert settings.openai_api_key is None
    assert settings.openai_admin_key is None


def test_health_reports_database(tmp_path: Path) -> None:
    try:
        from app.config import Settings
        from app.main import create_app
    except ModuleNotFoundError:
        Settings = None
        create_app = None

    assert Settings is not None and create_app is not None, "FastAPI application factory is missing"

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_unknown_api_route_uses_standard_error_envelope(tmp_path: Path) -> None:
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "route_not_found",
            "message": "API route not found",
            "retryable": False,
            "details": {},
        }
    }


def test_root_reports_frontend_not_built_when_dist_is_missing(tmp_path: Path) -> None:
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "missing-dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "frontend_not_built"


def test_built_frontend_and_spa_routes_are_served_from_fastapi(tmp_path: Path) -> None:
    from app.config import Settings
    from app.main import create_app

    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<main>1688 Agent</main>", encoding="utf-8")
    (assets / "app.js").write_text("window.agentReady = true", encoding="utf-8")
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=dist,
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )

    with TestClient(create_app(settings)) as client:
        root = client.get("/")
        spa_route = client.get("/dashboard")
        asset = client.get("/assets/app.js")
        missing_api = client.get("/api/does-not-exist")

    assert root.text == "<main>1688 Agent</main>"
    assert spa_route.text == "<main>1688 Agent</main>"
    assert asset.text == "window.agentReady = true"
    assert missing_api.status_code == 404
    assert missing_api.json()["error"]["code"] == "route_not_found"

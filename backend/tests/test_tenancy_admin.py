"""tenancy_admin CLI 与多账号登录的测试（W3-B）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.tenancy_admin import main as admin_main


def _settings(tmp_path: Path, login_users: str = "", name: str = ""):
    storage = tmp_path / ("storage" + name)
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=storage,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-secret",
        session_required=True,
        login_username="admin",
        login_password="admin123",
        login_users=login_users,
    )


@pytest.fixture()
def app(tmp_path):
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        yield client, settings


def test_cli_creates_tenant_and_user(app, tmp_path: Path):
    client, settings = app
    admin_main(["--no-env", "--database-url", f"sqlite:///{tmp_path / 'pilot.db'}", "create-tenant", "client-b", "客户乙"])
    admin_main(["--no-env", "--database-url", f"sqlite:///{tmp_path / 'pilot.db'}", "create-user", "client-b", "user-b", "客户乙对接人"])

    db = sqlite3.connect(tmp_path / "pilot.db")
    try:
        tenant = db.execute("SELECT name FROM tenants WHERE id='client-b'").fetchone()
        user = db.execute(
            "SELECT display_name, tenant_id FROM users WHERE id='user-b'"
        ).fetchone()
    finally:
        db.close()
    assert tenant == ("客户乙",)
    assert user == ("客户乙对接人", "client-b")


def test_second_credential_logs_into_its_own_tenant(app, tmp_path: Path):
    client, settings = app
    admin_main(["--no-env", "--database-url", f"sqlite:///{tmp_path / 'pilot.db'}", "create-tenant", "client-b", "客户乙"])
    admin_main(["--no-env", "--database-url", f"sqlite:///{tmp_path / 'pilot.db'}", "create-user", "client-b", "user-b", "客户乙对接人"])

    # 主账号照常
    assert client.post("/api/session", json={"username": "admin", "password": "admin123"}).status_code == 200
    # 第二凭据（.env 的 LOGIN_USERS 形态）→ 登录为 user-b
    second = _settings(tmp_path, login_users=(
        '[{"username":"buser","password":"bpass123","user_id":"user-b"}]'
    ), name="2")
    with TestClient(create_app(second)) as client_b:
        result = client_b.post("/api/session", json={"username": "buser", "password": "bpass123"})
        assert result.status_code == 200
        assert result.json()["user"]["id"] == "user-b"
        # 登录后文件接口可用（owner=user-b，与主账号互不可见由既有 user_id 隔离保证）
        assert client_b.get("/api/files").status_code == 200


def test_bad_login_users_json_is_ignored_not_fatal(app, tmp_path: Path):
    client, settings = app
    broken = _settings(tmp_path, login_users="not-json{{{", name="3")
    with TestClient(create_app(broken)) as client_broken:
        assert client_broken.post(
            "/api/session", json={"username": "admin", "password": "admin123"}
        ).status_code == 200, "LOGIN_USERS 坏了不能把主账号登录打挂"


def test_credential_without_provisioned_user_is_rejected(app, tmp_path: Path):
    client, settings = app
    ghost = _settings(tmp_path, login_users=(
        '[{"username":"ghost","password":"pw123456","user_id":"no-such-user"}]'
    ), name="4")
    with TestClient(create_app(ghost)) as client_ghost:
        result = client_ghost.post("/api/session", json={"username": "ghost", "password": "pw123456"})
        assert result.status_code == 401
        assert result.json()["error"]["code"] == "user_not_provisioned"

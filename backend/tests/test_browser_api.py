"""专用浏览器「一键启动 / 状态」接口的测试。

重点验的是**错了会出事故**的几条：

1. **幂等** —— 端口活着就复用，绝不重复起（两个实例抢同一个 profile 会弄坏登录态）；
2. **边界** —— 留在会话墙后 + 只许本机直连（经反代进来的外部请求一律 403）；
3. **失败有出口** —— 找不到浏览器给 409 和「怎么办」，起不来给 500 和原因；
4. **note 回答「下一步干嘛」** —— 界面直接显示它，不停在「起来了」。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import browser as browser_api
from app.main import PUBLIC_API_PATHS, create_app
from app.services.collector import client_browser as cb


def _version(port: int = 19223) -> dict:
    return {"Browser": f"Chrome/154.0 (test, port {port})"}


@pytest.fixture()
def client(tmp_path):
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    return TestClient(create_app(settings))


# ---------------------------------------------------------------- 会话墙

def test_launch_is_not_public():
    """能启动浏览器的接口**必须在会话墙后** —— 漏进豁免名单等于公网可控本机。"""
    assert "/api/browser/launch" not in PUBLIC_API_PATHS
    assert "/api/browser/status" not in PUBLIC_API_PATHS


def test_launch_rejects_proxied_requests(client, monkeypatch):
    """经 nginx 反代进来的请求：来源是 127.0.0.1，但带着代理头 —— 必须拦。"""
    monkeypatch.setattr(browser_api.cb, "launch", lambda *a, **kw: pytest.fail("不该走到启动"))
    response = client.post(
        "/api/browser/launch", headers={"x-forwarded-for": "203.0.113.7"},
    )
    assert response.status_code == 403


# ---------------------------------------------------------------- status

def test_status_reports_dead_port_as_unavailable(client, monkeypatch):
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    body = client.get("/api/browser/status").json()
    assert body["browser_available"] is False


def test_status_reports_alive_browser_with_version(client, monkeypatch):
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: _version(port))
    body = client.get("/api/browser/status").json()
    assert body["browser_available"] is True
    assert "Chrome/154.0" in body["version"]


# ---------------------------------------------------------------- launch

def test_launch_reuses_alive_browser_without_starting_a_second_one(client, monkeypatch):
    """幂等是**事故级**约束：端口活着还去起第二个实例 = 抢 profile 弄坏登录态。"""
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: _version())
    monkeypatch.setattr(
        browser_api.cb, "launch",
        lambda *a, **kw: pytest.fail("端口活着时绝不允许再起一个实例"),
    )

    body = client.post("/api/browser/launch").json()
    assert body["browser_available"] is True
    assert body["reused"] is True
    assert body["port"] == cb.DEFAULT_CDP_PORT


def test_launch_cold_start_reports_next_step(client, monkeypatch):
    """冷启动成功后，note 必须回答「下一步干嘛」—— 已登录就说能直接补录。"""
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    monkeypatch.setattr(browser_api.cb, "find_browser_executable",
                        lambda: (r"C:\...\chrome.exe", "chrome"))
    monkeypatch.setattr(browser_api.cb, "launch", lambda profile, **kw: {
        "pid": 4242, "port": kw["port"], "kind": "chrome",
        "reused": False, "profile": str(profile),
    })
    probe = cb.LoginProbe(state=cb.LoginState.LOGGED_IN, reason="落在业务域（测试）")
    monkeypatch.setattr(browser_api.cb, "probe_login", lambda port, **kw: probe)

    body = client.post("/api/browser/launch").json()
    assert body["reused"] is False
    assert body["login"]["state"] == "logged_in"
    assert "可以直接补录" in body["note"]


def test_launch_cold_start_logged_out_tells_how_to_login(client, monkeypatch):
    probe = cb.LoginProbe(state=cb.LoginState.LOGGED_OUT, reason="落在登录页（测试）")
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    monkeypatch.setattr(browser_api.cb, "find_browser_executable",
                        lambda: (r"C:\...\chrome.exe", "chrome"))
    monkeypatch.setattr(browser_api.cb, "launch", lambda profile, **kw: {
        "pid": 4242, "port": kw["port"], "kind": "chrome",
        "reused": False, "profile": str(profile),
    })
    monkeypatch.setattr(browser_api.cb, "probe_login", lambda port, **kw: probe)

    body = client.post("/api/browser/launch").json()
    assert body["login"]["state"] == "logged_out"
    assert "扫" in body["note"]


def test_launch_probe_failure_does_not_fail_a_successful_start(client, monkeypatch):
    """探登录态**允许失败** —— 起来了就是起来了，不能让一次成功的启动变报错。"""
    def boom(port, **kw):
        raise RuntimeError("探测挂了（测试）")

    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    monkeypatch.setattr(browser_api.cb, "find_browser_executable",
                        lambda: (r"C:\...\chrome.exe", "chrome"))
    monkeypatch.setattr(browser_api.cb, "launch", lambda profile, **kw: {
        "pid": 4242, "port": kw["port"], "kind": "chrome",
        "reused": False, "profile": str(profile),
    })
    monkeypatch.setattr(browser_api.cb, "probe_login", boom)

    body = client.post("/api/browser/launch").json()
    assert body["browser_available"] is True
    assert body["login"] is None
    assert "没判出来" in body["note"]


def test_launch_without_any_browser_gives_409_and_a_way_out(client, monkeypatch):
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    monkeypatch.setattr(browser_api.cb, "find_browser_executable", lambda: None)

    response = client.post("/api/browser/launch")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_browser"


def test_launch_failure_surfaces_the_reason(client, monkeypatch):
    """启动失败必须带原因回来 —— 把「起不来」原样吞成 500 空话，人没法排障。"""
    def broken_launch(profile, **kw):
        raise RuntimeError("Chrome 启动后立刻退出（码 0）（测试）")

    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    monkeypatch.setattr(browser_api.cb, "find_browser_executable",
                        lambda: (r"C:\...\chrome.exe", "chrome"))
    monkeypatch.setattr(browser_api.cb, "launch", broken_launch)

    response = client.post("/api/browser/launch")
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "launch_failed"
    assert "立刻退出" in error["message"]


# ---------------------------------------------------------------- 空 tenant

def test_launch_rejects_blank_tenant(client, monkeypatch):
    """tenant 为空会让 `default_profile_dir` 抛 ValueError —— 在这里就拦成 422。"""
    monkeypatch.setattr(browser_api.cb, "cdp_alive", lambda port, **kw: None)
    response = client.post("/api/browser/launch?tenant=%20")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "bad_tenant"

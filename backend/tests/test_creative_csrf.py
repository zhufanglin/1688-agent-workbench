"""两个线上报错的回归：跨站写入 403、默认模型"未配置"。

**都来自真实反馈**（2026-09-16 用户实测），所以判据按实测现象写死：
  1. `POST /studio/api/jobs` 不带 Origin → 通过；带 Origin → **403 拒绝跨站写入**。
     根因是反代把端口抹了（nginx `Host $host`），而 Origin 带端口。
  2. 服务器上 gpt-image-2.5 没钥匙、ARK 的三把 seedream 是好的，
     草稿却写死 `model_id:'image25'` → 一打开界面对着"未配置"的模型。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.creative_studio.api import _hostname, create_app
from app.creative_studio.config import Settings as StudioSettings


def test_hostname_drops_the_port():
    """端口必须丢掉 —— 反代传的 Host 没有端口，浏览器 Origin 有。"""
    assert _hostname('http://8.163.59.118:8080') == '8.163.59.118'
    assert _hostname('8.163.59.118') == '8.163.59.118'
    assert _hostname('http://127.0.0.1:8131') == '127.0.0.1'
    assert _hostname('HTTPS://Example.COM:443') == 'example.com'
    # IPv6 字面量：按冒号切会切坏，所以用 urlsplit
    assert _hostname('http://[::1]:8080') == '::1'
    assert _hostname('') == '' and _hostname(None) == ''


# 注意：这个夹具直接建的是**子应用**，它的路由是 `/api/...`；
# `/studio` 前缀是工作台挂载时加的（挂载后的行为已在线实测，见
# scripts/diag_studio_errors.py 的输出）。
@pytest.fixture
def client(tmp_path):
    settings = StudioSettings(vision_key='test-key')
    app = create_app(data_dir=tmp_path / 'data', settings=settings,
                     provider_factory=lambda: None)
    with TestClient(app) as http:
        yield http


def test_same_host_different_port_is_not_cross_site(client):
    """这就是用户撞到的那次：同主机、带端口 → 以前 403，现在必须放行。

    放行不代表"通过了校验"—— 请求会走到接口自己的参数校验（422），
    关键是**不能停在 403**。
    """
    response = client.post('/api/jobs', json={},
                           headers={'Origin': 'http://8.163.59.118:8080',
                                    'Host': '8.163.59.118'})
    assert response.status_code != 403, response.text
    assert response.json().get('detail') != '拒绝跨站写入'


def test_a_real_other_site_is_still_refused(client):
    """另一台主机的 Origin 仍要挡住 —— 修的是假阳性，不是把 CSRF 关掉。"""
    response = client.post('/api/jobs', json={},
                           headers={'Origin': 'http://evil.example',
                                    'Host': '8.163.59.118'})
    assert response.status_code == 403
    assert response.json()['detail'] == '拒绝跨站写入'


def test_no_origin_still_passes(client):
    """非浏览器请求（没有 Origin 头）照旧放行 —— 与原行为一致。"""
    assert client.post('/api/jobs', json={}).status_code != 403


def test_get_is_never_refused(client):
    assert client.get('/api/catalog',
                      headers={'Origin': 'http://evil.example'}).status_code == 200

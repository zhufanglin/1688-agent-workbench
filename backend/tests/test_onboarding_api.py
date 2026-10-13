"""引导页接口的测试。

重点验三件事，每件都是「错了不会报错、只会静默出事」的那种：

1. **豁免名单里有它** —— 漏了的后果是客户第一屏就 401，卡在「要先登录才能登录」。
2. **只许本机直连** —— 这个接口能启动浏览器、导航页面，敞到公网就是远程操控入口。
   而且**判据不能只看来源地址**：经 nginx 反代时来源就是 127.0.0.1。
3. **技术细节不漏到客户界面上** —— `detail` 默认不许发出去。
"""
from __future__ import annotations

import json
import re

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import onboarding as onboarding_api
from app.main import PUBLIC_API_PATHS
from app.services.collector import onboarding


def make_request(client_host: str = "127.0.0.1", headers: dict | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({
        "type": "http", "method": "GET", "path": "/", "headers": raw,
        "client": (client_host, 43210), "query_string": b"", "scheme": "http",
    })


# ------------------------------------------------------------ ① 豁免名单

def test_onboarding_endpoints_are_exempt_from_the_session_wall():
    """**客户第一次打开引导页时还没登录。**

    这几个接口若受会话保护，客户就卡在「要先登录才能登录」的死循环里 ——
    而且是**第一屏**，连他自己都没机会看到任何提示。
    """
    assert "/api/onboarding/first-run/stream" in PUBLIC_API_PATHS
    assert "/api/onboarding/qr" in PUBLIC_API_PATHS


def test_the_session_exemption_list_stays_small_and_explicit():
    """豁免名单是**精确列出**的，不是前缀匹配。

    这条测试的作用不是"验功能"，而是**在有人图方便改成前缀豁免时拦一下**：
    前缀豁免一旦成立，将来谁往那个前缀下加个危险接口，就是静默敞开。
    """
    assert isinstance(PUBLIC_API_PATHS, frozenset), "必须是不可变集合，防止被运行时改掉"
    assert len(PUBLIC_API_PATHS) <= 8, "豁免名单在悄悄变长，逐个重新审一遍它凭什么免检"


# ------------------------------------------------------------ ② 只许本机直连

def test_direct_loopback_is_allowed():
    onboarding_api._require_loopback(make_request("127.0.0.1"))  # 不抛就算过


def test_testclient_and_ipv6_loopback_are_allowed():
    onboarding_api._require_loopback(make_request("::1"))
    onboarding_api._require_loopback(make_request("testclient"))


@pytest.mark.parametrize("header", ["x-forwarded-for", "x-real-ip"])
def test_proxied_request_is_rejected_even_when_it_looks_local(header: str):
    """**这条是反代场景的关键判据。**

    经 nginx 反代时，`request.client.host` **就是** `127.0.0.1` ——
    只看来源地址等于完全没拦。所以还必须"没有代理头"。
    """
    with pytest.raises(HTTPException) as caught:
        onboarding_api._require_loopback(
            make_request("127.0.0.1", {header: "203.0.113.9"})
        )
    assert caught.value.status_code == 403


def test_remote_client_is_rejected():
    with pytest.raises(HTTPException) as caught:
        onboarding_api._require_loopback(make_request("203.0.113.9"))
    assert caught.value.status_code == 403


# ------------------------------------------------------------ ③ 细节不外漏

def test_payload_hides_detail_unless_debug_is_on():
    """`detail` 是给排障的（可能有 cookie / 端口 / 拦截页地址这类词）。

    客户界面上不该出现 —— 他在这个页面唯一要判断的是"我该干嘛"。
    """
    progress = onboarding.Progress(
        onboarding.Step.BLOCKED, "有一步需要你来处理。",
        detail="落在平台拦截页（cloud_ip_bl）", action_hint="请联系你的服务方",
    )

    plain = onboarding_api._payload(progress, debug=False)
    assert plain["detail"] == ""
    assert "cloud_ip_bl" not in json.dumps(plain, ensure_ascii=False)

    verbose = onboarding_api._payload(progress, debug=True)
    assert "cloud_ip_bl" in verbose["detail"]


def test_payload_carries_what_the_page_needs():
    progress = onboarding.Progress(
        onboarding.Step.WAIT_SCAN, "请扫码登录", action_hint="用手机扫一下",
        percent=60, waited=8.0,
    )
    payload = onboarding_api._payload(progress, debug=False)
    for key in ("step", "message", "actionHint", "percent", "waited", "finished", "ok"):
        assert key in payload
    assert payload["step"] == "wait_scan"
    assert payload["finished"] is False


# ------------------------------------------------------------ 页面文件

def test_start_page_exists():
    assert onboarding.START_PAGE.exists(), f"引导页文件缺失：{onboarding.START_PAGE}"


def test_start_page_is_self_contained():
    """**页面不许引用外部资源。**

    客户电脑可能网慢甚至断网。引一个 CDN 字体，首屏就会白几秒 ——
    而那几秒里客户正盯着一个白屏怀疑「这东西是不是坏了」。
    """
    html = onboarding.START_PAGE.read_text(encoding="utf-8")
    external = re.findall(r'(?:src|href)\s*=\s*["\']https?://[^"\']+', html)
    assert not external, f"页面引了外部资源：{external}"


def test_start_page_shows_the_three_steps():
    html = onboarding.START_PAGE.read_text(encoding="utf-8")
    for step in ("检查运行环境", "启动浏览器", "登录你的 1688 账号"):
        assert step in html, f"页面上少了这一步：{step}"


def test_start_page_never_claims_to_login_on_your_behalf():
    """页面上必须能看出「不会替你登录」—— 这是客户最该事先知道的一件事。"""
    html = onboarding.START_PAGE.read_text(encoding="utf-8")
    assert "不会" in html or "不需要你做任何事" in html

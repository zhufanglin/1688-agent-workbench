"""`open_api`（1688 开放平台通道）的测试。

★ 这一层的**核心风险只有一个：签名写错**。而它的报错通常是服务端一句
「签名验证失败」—— 看不出是排序错了、拼接方式错了、还是哈希算法错了。

所以这里的做法是：**拿官方文档给的两个测试向量当断言**。
它们能逐字复现，才说明这套实现对；改坏了就当场红。

（另外锁住"不许再退回 MD5"这条 —— 我们自己的调研文档和网上大量博客都写的是 MD5，
那是旧 TOP/淘宝那套。照抄它就调不通，而且看起来"代码写得挺对"。）
"""

from __future__ import annotations

import os

import pytest

from app.services.collector import open_api as oa


# ---------------------------------------------------------------- 官方向量

def test_api_call_official_vector():
    """★ 官方向量 1：API 调用签名（`open.1688.com/doc/signature.htm`）。

    urlPath = `param2/1/system/currentTime/1000000`，参数 `b=2&a=1`，
    secretKey = `test123` ⇒ 签名 `33E54F4F7B989E3E0E912D3FBD2F1A03CA7CCE88`。
    """
    payload = oa.signature_payload("param2/1/system/currentTime/1000000", {"b": "2", "a": "1"})
    assert payload == "param2/1/system/currentTime/1000000a1b2", "key 要按升序排，且 k/v 直连"
    assert oa.sign("param2/1/system/currentTime/1000000", {"b": "2", "a": "1"}, "test123") == (
        "33E54F4F7B989E3E0E912D3FBD2F1A03CA7CCE88"
    )


def test_authorize_official_vector():
    """★ 官方向量 2：授权请求签名（没有 urlPath，只用参数）。

    参数 `client_id=10000&site=china&redirect_uri=http://localhost:8888&state=test`，
    secret = `abcd` ⇒ 签名 `CA538FE6B2180496B77EB46D0EBB5A2EA7A2418B`。
    """
    params = {
        "client_id": "10000",
        "site": "china",
        "redirect_uri": "http://localhost:8888",
        "state": "test",
    }
    assert oa.signature_payload("", params) == (
        "client_id10000redirect_urihttp://localhost:8888sitechinastatetest"
    )
    assert oa.sign("", params, "abcd") == "CA538FE6B2180496B77EB46D0EBB5A2EA7A2418B"


def test_it_is_hmac_sha1_not_md5():
    """★★ **不许退回 MD5。**

    我们自己的调研文档与网上大量博客都写「MD5，AppSecret 前后各拼一次」——
    那是旧 TOP/淘宝那套。用 MD5 算同一个官方向量得到的是**另一个值**。
    这条测试的作用是：谁哪天"顺手改回 MD5"，这里立刻红。
    """
    import hashlib

    payload = "param2/1/system/currentTime/1000000a1b2"
    md5_style = hashlib.md5(f"test123{payload}test123".encode()).hexdigest().upper()
    assert md5_style != "33E54F4F7B989E3E0E912D3FBD2F1A03CA7CCE88", (
        "如果 MD5 也能算出官方向量，那说明我对算法的判断错了 —— 去重读文档"
    )
    assert oa.sign("param2/1/system/currentTime/1000000", {"b": "2", "a": "1"}, "test123") == (
        "33E54F4F7B989E3E0E912D3FBD2F1A03CA7CCE88"
    )


def test_signature_is_uppercase_hex_of_40_chars():
    value = oa.sign("param2/1/a/b/1", {"x": "1"}, "s")
    assert len(value) == 40 and value == value.upper()
    int(value, 16)  # 必须是合法十六进制


def test_signing_without_a_secret_says_which_env_var_is_missing():
    """★ 缺 secret 要报**变量名**，不是丢一个 KeyError —— 报错要能直接照着做。"""
    with pytest.raises(oa.MissingCredentials, match=oa.ENV_APP_SECRET):
        oa.sign("param2/1/a/b/1", {"x": "1"}, "")


# ---------------------------------------------------------------- URL 拼装

def test_url_path_starts_at_the_protocol_segment():
    """★ `urlPath` **不含前导斜杠**（从 `param2` 开始）—— 多一个斜杠签名就不对。"""
    path = oa.url_path_for("com.alibaba.product", "alibaba.product.get", "100000")
    assert path == "param2/2/com.alibaba.product/alibaba.product.get/100000"
    assert not path.startswith("/")


def test_build_url_puts_signature_last_and_leaves_values_unencoded():
    """★ 参数值**不编码**（官方示例如此）—— 这是一处**未验证**的取舍，锁住现状。

    真遇到需要编码的值时要实测，别想当然。（模块头已标明这一条。）
    """
    creds = oa.Credentials(app_key="100000", app_secret="test123", access_token="tok")
    url = oa.build_url("system", "currentTime", {"b": "2", "a": "1"}, credentials=creds)
    query = url.split("?", 1)[1]
    assert query.endswith("_aop_signature=" + query.rsplit("=", 1)[1])
    assert query.index("a=1") < query.index("b=2"), "查询串要按 key 排序（保证 URL 确定）"
    assert "access_token=tok" in query
    assert "_aop_timestamp=" in query
    assert url.startswith(f"{oa.GATEWAY}/openapi/param2/2/system/currentTime/100000?")


def test_build_url_without_app_key_reports_the_env_var():
    with pytest.raises(oa.MissingCredentials, match=oa.ENV_APP_KEY):
        oa.build_url("a", "b", {}, credentials=oa.Credentials(app_key="", app_secret="s"))


# ---------------------------------------------------------------- 凭据

def test_credentials_read_from_env_without_inventing_values(monkeypatch):
    monkeypatch.delenv(oa.ENV_APP_KEY, raising=False)
    monkeypatch.delenv(oa.ENV_APP_SECRET, raising=False)
    creds = oa.read_credentials()
    assert not creds.ready
    assert set(creds.missing()) == {oa.ENV_APP_KEY, oa.ENV_APP_SECRET}


def test_setup_hint_names_the_next_actions_instead_of_saying_error(monkeypatch):
    """★ 缺凭据**不是故障**，是"前置步骤还没做" —— 提示要能照着做，别只说一句失败。"""
    hint = oa.setup_hint(oa.Credentials(app_key="", app_secret=""))
    assert "open.1688.com" in hint
    assert oa.ENV_APP_KEY in hint and oa.ENV_APP_SECRET in hint
    assert oa.ENV_ACCESS_TOKEN in hint, "商品类接口还要 access_token，这条不能漏"
    assert "都没实调验证过" in hint, "门槛是未验证的，提示里要如实说"


def test_hint_distinguishes_missing_token_from_missing_app(monkeypatch):
    creds = oa.Credentials(app_key="k", app_secret="s")
    hint = oa.setup_hint(creds)
    assert oa.ENV_ACCESS_TOKEN in hint
    assert "必须" in hint
    assert oa.setup_hint(oa.Credentials(app_key="k", app_secret="s", access_token="t")) == "凭据齐了。"


# ---------------------------------------------------------------- 调用（注入 transport）

def test_call_keeps_the_raw_body_even_when_it_is_an_error():
    """★ 探通路阶段要的就是**原文**：错误体里往往写着真正的下一步。"""
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text='{"error_code":"400","error_message":"签名验证失败"}',
                              headers={"content-type": "application/json"})

    creds = oa.Credentials(app_key="1", app_secret="s", access_token="t")
    result = oa.call("com.alibaba.product", "alibaba.product.get", {"productID": 1},
                     credentials=creds, transport=httpx.MockTransport(handler))
    assert result.status == 500
    assert result.model["error_message"] == "签名验证失败", "错误原文必须留得住"
    assert not result.ok


def test_call_reports_a_transport_failure_by_name():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    creds = oa.Credentials(app_key="1", app_secret="s")
    with pytest.raises(oa.OpenApiError, match="ConnectTimeout"):
        oa.call("a", "b", {}, credentials=creds, transport=httpx.MockTransport(handler))

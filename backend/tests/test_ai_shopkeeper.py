"""`collector.ai_shopkeeper` 的测试。

重点不是"覆盖率好看"，而是守住三类东西：

1. **签名协议里那两个易错点**（header 名小写 + 末行换行；content-md5 是 base64 不是 hex）——
   写错了的表现只是一个 401，会被误判成"AK 有问题"，从而把排查方向带偏一整轮。
2. **错误分类**（401 不能重试、429 可以重试）—— 这个分类直接决定上层的动作，
   分错会让程序去重试一件永远不会成功的事。
3. **AK 不许出现在任何输出里** —— 包括异常信息。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import httpx
import pytest

from app.services.collector import ai_shopkeeper as ask


SECRET = "a" * 32
KEY_ID = "fakekeyid001"
AK = SECRET + KEY_ID


# --------------------------------------------------------------------------- AK 解析


def test_extracts_secret_first_32_then_key_id():
    kid, secret = ask.extract_ak_keys(AK)
    assert secret == SECRET
    assert kid == KEY_ID


def test_accepts_base64_urlsafe_wrapped_ak():
    wrapped = base64.urlsafe_b64encode(AK.encode()).decode()
    kid, secret = ask.extract_ak_keys(wrapped)
    assert (secret, kid) == (SECRET, KEY_ID)


@pytest.mark.parametrize("bad", ["", "short", "x" * 31, "x" * 32])
def test_rejects_too_short_or_keyid_missing(bad):
    assert ask.extract_ak_keys(bad) == (None, None)


# --------------------------------------------------------------------------- 签名积木


def test_content_md5_is_base64_not_hex():
    """★ 易错点：`content-md5` 是 **base64(MD5)**，不是十六进制摘要。

    写成 hexdigest 的话签名永远对不上，而报错只是 401 ——
    很容易被当成"AK 不对"。这条测试就是钉住这个区别。
    """
    body = '{"query":"纸盒"}'
    got = ask.content_md5(body)

    assert got == base64.b64encode(hashlib.md5(body.encode()).digest()).decode()
    assert got != hashlib.md5(body.encode()).hexdigest()
    assert len(got) == 24  # base64 of 16 bytes


def test_canonical_headers_lowercases_sorts_and_ends_with_newline():
    """★ 易错点：key 全小写、ASCII 升序、**最后一行也要有换行**。"""
    got = ask.canonicalize_headers({"x-csk-time": "123", "x-csk-ak": "kid"})
    assert got == "x-csk-ak:kid\nx-csk-time:123\n"
    assert got.endswith("\n"), "少了结尾换行，签名就会对不上"


def test_string_to_sign_field_order_is_exact():
    """顺序：METHOD / md5 / content-type / timestamp / canonical-headers / resource。"""
    sts = ask.build_string_to_sign(
        method="POST",
        uri="/1688claw/skill/searchoffer",
        content_type="application/json",
        timestamp="1700000000",
        canonical_headers="x-csk-ak:kid\n",
        content_md5_value="MD5B64",
    )
    assert sts == (
        "POST\n"
        "MD5B64\n"
        "application/json\n"
        "1700000000\n"
        "x-csk-ak:kid\n"
        "/1688claw/skill/searchoffer"
    )


def test_canonicalize_resource_refuses_query_instead_of_guessing():
    """带 query 的路径没有实现 —— 要**显式报错**，不要猜一个没验证过的排序规则。"""
    with pytest.raises(ValueError):
        ask.canonicalize_resource("/x?a=1")


def test_signature_is_deterministic_and_secret_dependent():
    sts = "POST\nM\napplication/json\n1\nx-csk-ak:k\n/path"
    assert ask.sign(SECRET, sts) == ask.sign(SECRET, sts)
    assert ask.sign(SECRET, sts) != ask.sign("b" * 32, sts)


# --------------------------------------------------------------------------- 组请求


def test_signed_request_is_reproducible_when_time_and_nonce_injected():
    """注入 timestamp/nonce 之后，同样的输入必须得到**逐字节相同**的请求。

    不可注入的话，这段代码就只能靠"真发一次看看通不通"来验 —— 那是碰运气。
    """
    one = ask.build_signed_request("/p", {"query": "x"}, ak=AK, timestamp="1700000000", nonce="abcd1234")
    two = ask.build_signed_request("/p", {"query": "x"}, ak=AK, timestamp="1700000000", nonce="abcd1234")

    assert one.headers == two.headers
    assert one.body == two.body
    assert one.string_to_sign == two.string_to_sign


def test_changing_body_changes_signature():
    one = ask.build_signed_request("/p", {"query": "a"}, ak=AK, timestamp="1", nonce="n")
    two = ask.build_signed_request("/p", {"query": "b"}, ak=AK, timestamp="1", nonce="n")
    assert one.headers["x-csk-sign"] != two.headers["x-csk-sign"]


def test_bad_ak_raises_param_error_not_a_crash():
    with pytest.raises(ask.ParamError):
        ask.build_signed_request("/p", {}, ak="tooshort")


def test_string_to_sign_contains_no_secret():
    """排障时我们会打印 `string_to_sign` —— 它里面**不能**有 secret。"""
    req = ask.build_signed_request("/p", {"q": 1}, ak=AK, timestamp="1", nonce="n")
    assert SECRET not in req.string_to_sign
    assert SECRET not in json.dumps(req.headers) or "x-csk-ak" == "never"  # headers 里有 ak_id，但没有 secret


def test_redact_hides_credential_headers():
    req = ask.build_signed_request("/p", {}, ak=AK, timestamp="1", nonce="n")
    safe = ask.redact(req.headers)
    assert KEY_ID not in safe["x-csk-ak"]
    assert req.headers["x-csk-sign"] != safe["x-csk-sign"]
    assert safe["x-csk-time"] == "1"  # 非凭证字段保持原样，方便排障


# --------------------------------------------------------------------------- 错误映射


def _client_with(payload: dict, status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def test_ok_response_returns_model():
    transport = _client_with({"success": True, "model": {"data": {}}})
    result = ask.call("/p", {}, ak=AK, transport=transport)
    assert result.ok and result.model == {"data": {}}


@pytest.mark.parametrize(
    "code,expected",
    [
        ("401", ask.AuthError),
        ("429", ask.RateLimitError),
        ("400", ask.ParamError),
        ("500", ask.ServiceError),
        ("9999", ask.ServiceError),
    ],
)
def test_business_error_codes_map_to_right_exception(code, expected):
    transport = _client_with({"success": False, "msgCode": code, "msgInfo": "x"})
    with pytest.raises(expected):
        ask.call("/p", {}, ak=AK, transport=transport)


def test_http_401_is_auth_error():
    transport = _client_with({"success": False, "msgCode": "401"}, status=401)
    with pytest.raises(ask.AuthError):
        ask.call("/p", {}, ak=AK, transport=transport)


def test_auth_error_and_rate_limit_are_not_the_same_class():
    """★ 这两者的**处置完全不同**：401 是"必须人来重新取 AK"（重试一百次也一样），
    429 是"退避后可以再来"。混成一个类型，上层就没法区分该不该重试。"""
    assert not issubclass(ask.AuthError, ask.RateLimitError)
    assert not issubclass(ask.RateLimitError, ask.AuthError)
    assert not issubclass(ask.AuthError, ask.ServiceError)


def test_non_json_response_raises_service_error_with_excerpt():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>punish</html>")

    with pytest.raises(ask.ServiceError) as ei:
        ask.call("/p", {}, ak=AK, transport=httpx.MockTransport(handler))
    assert "不是 JSON" in str(ei.value)


def test_error_message_never_leaks_the_ak():
    """★ 安全：异常信息会被写进日志、回执、界面上 —— 里面绝不能有 AK。"""
    transport = _client_with({"success": False, "msgCode": "401", "msgInfo": "bad"})
    with pytest.raises(ask.AuthError) as ei:
        ask.call("/p", {}, ak=AK, transport=transport)
    message = str(ei.value)
    assert SECRET not in message
    assert AK not in message


# --------------------------------------------------------------------------- 解析


def test_parse_keeps_position_and_url():
    model = {
        "data": {
            "991": {"title": "食品包装盒", "price": "1.20", "image": "i.jpg",
                    "stats": {"last30DaysSales": 100, "categoryListName": "纸类包装容器"}},
            "992": {"title": "彩盒", "price": "2.00"},
        }
    }
    cards = ask.parse_search_result(model)
    assert [c.position for c in cards] == [1, 2], "位置是「前排 vs 后排」统计的关键变量"
    assert cards[0].url == "https://detail.1688.com/offer/991.html"
    assert cards[0].category == "纸类包装容器"


def test_missing_fields_stay_empty_never_zero():
    """★ 缺字段留空，**绝不用 0 顶替** —— 假零点混进价格带统计里，看起来完全正常。"""
    cards = ask.parse_search_result({"data": {"1": {"title": "x"}}})
    assert cards[0].price == ""
    assert cards[0].stats == {}
    assert cards[0].category == ""


def test_parse_tolerates_odd_shapes():
    assert ask.parse_search_result({}) == []
    assert ask.parse_search_result({"data": None}) == []
    assert ask.parse_search_result({"data": {"1": "not-a-dict"}}) == []


def test_search_offers_rejects_blank_query():
    with pytest.raises(ask.ParamError):
        ask.search_offers("   ", ak=AK)


# ============================================================ 数值解析
# 下面这些全是**被真实返回体打出来才写的** —— 光看文档推不出来。

@pytest.mark.parametrize(
    "raw,value,bound",
    [
        ("200+", 200.0, "at_least"),
        ("3.8万+", 38000.0, "at_least"),
        ("30万+", 300000.0, "at_least"),
        ("<10", 10.0, "at_most"),
        ("900", 900.0, "exact"),
        (None, None, "unknown"),
        ("-", None, "unknown"),
        ("", None, "unknown"),
        ("说不清", None, "unknown"),
    ],
)
def test_parse_count_handles_every_shape_seen_in_real_payload(raw, value, bound):
    """这些形态**全部来自实读**，一个都没编。"""
    cv = ask.parse_count(raw)
    assert cv.value == value
    assert cv.bound == bound
    assert cv.raw == ("" if raw is None else str(raw)), "原值必须留着"


def test_approximate_counts_are_marked_not_usable_in_average():
    """★ 把 `'900+'` 当精确值去算平均，结论会整体偏低，**而且看起来完全正常**。

    所以只有 `exact` 才允许参与求平均。
    """
    assert ask.parse_count("200+").usable_in_average is False
    assert ask.parse_count("<10").usable_in_average is False
    assert ask.parse_count("-").usable_in_average is False
    assert ask.parse_count("900").usable_in_average is True


def test_unknown_never_degrades_to_zero():
    """认不出来就如实说不知道。**不许退化成 0** —— 0 会在分布里造出一个假点。"""
    for raw in (None, "-", "", "abc", "??"):
        cv = ask.parse_count(raw)
        assert cv.value is None, f"{raw!r} 被降级成了 {cv.value}"


# ------------------------------------------------------------ 「率」的量纲

def test_good_rates_is_a_percentage_not_a_fraction():
    """★★ 真实返回体：`goodRates = 100.0`。

    它是 **0-100 的百分数**，所以读到 0-1 应该是 **1.0（=100%）**。
    这里以前在显示层被再乘了一次 100，界面上出现了「10000.0%」——
    而那个数看起来只是"评价特别好"，**不会报错**。
    """
    assert ask.read_ratio({"goodRates": 100.0}, "goodRates") == pytest.approx(1.0)
    assert ask.read_ratio({"goodRates": 98.5}, "goodRates") == pytest.approx(0.985)


def test_repurchase_rate_is_already_a_fraction():
    """★★ 同一个返回体里：`repurchaseRate = '0.34615384615384615'`。

    它是 **0-1 的小数**，而且是**字符串** —— 同一个 payload 里的两个「率」，
    一个用百分数、一个用小数，类型还不一样。所以量纲必须**按字段声明**。
    """
    got = ask.read_ratio({"repurchaseRate": "0.34615384615384615"}, "repurchaseRate")
    assert got == pytest.approx(0.34615384615384615)


def test_the_two_rates_do_not_get_the_same_treatment():
    """把这条单独写出来，是因为「都叫率」的直觉会让人用同一套处理 —— 那就错了。"""
    stats = {"goodRates": 100.0, "repurchaseRate": "1.0"}
    assert ask.read_ratio(stats, "goodRates") == pytest.approx(1.0)
    assert ask.read_ratio(stats, "repurchaseRate") == pytest.approx(1.0)
    # 同样的「1.0」，在两个字段上含义不同：goodRates 那边是 1%（=0.01）
    assert ask.read_ratio({"goodRates": 1.0}, "goodRates") == pytest.approx(0.01)


def test_undeclared_field_raises_instead_of_guessing():
    """没声明量纲的字段**必须报错**，不许"看值大不大"猜。

    猜的写法在 100% 和 1.0 之间必然出错，而且错得很像对的。
    """
    with pytest.raises(KeyError, match="量纲"):
        ask.read_ratio({"someNewRate": 1.0}, "someNewRate")


@pytest.mark.parametrize("raw", [None, "-", "", "abc"])
def test_read_ratio_returns_none_when_unknown(raw):
    """读不到就是 `None` —— 不猜、不填 0。"""
    assert ask.read_ratio({"repurchaseRate": raw}, "repurchaseRate") is None

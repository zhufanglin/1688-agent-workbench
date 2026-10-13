"""平台类目源与标题助手的单元测试。

两者都不碰网络、不碰真实模型：
  * 类目：只测纯函数（路径归一、比对键、缓存读写）—— 真正的"去平台查"是 IO，
    由 `scripts/probe_category_source.py` 那种真机探针负责，这里不假装能测。
  * 标题：把模型换成一个假的 `chat.completions.create`，测的是
    **我们怎么解析和约束模型输出**（超长要标出来、非 JSON 要报清楚、
    不许把建议自动填进表单）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import listing_draft_binding
from app.services.listing_categories import (
    CategorySource,
    _Cache,
    leaf_of,
    path_key,
    pretty_path,
)
from app.services.listing_draft_binding import (
    DraftBindingReader,
    _NO_DRAFT_NOTE,
    _OPERATOR_NEW_NOTE,
    _PROBE_FAILED_NOTE,
)
from app.services.listing_offline.http_bridge import ListingBridgeError
from app.services.listing_title_assist import (
    MAX_TITLE_CHARS,
    TitleAssist,
    _parse_json,
)


class Settings:
    def __init__(self, tmp_path: Path, *, key: str | None = "test-key") -> None:
        self.storage_dir = tmp_path / "storage"
        self.listing_browser_cdp_port = 0
        self.ark_api_key = type("S", (), {"get_secret_value": lambda self: key})() if key else None
        self.ark_base_url = "https://example.invalid/api/v3"
        self.ark_model_balanced = "fake-balanced"
        self.ark_model_deep = "fake-deep"


# ------------------------------------------------------------------ 类目

def test_platform_paths_are_normalised_for_display_but_compared_loosely():
    """平台用 `>` 连着给（`包装>纸类包装容器>纸盒`）。展示要可读，比对要宽容。

    这两件事必须分开：展示层加空格，比对时把空格全去掉 ——
    否则「用户从平台选的」和「资料里存的」会因为有空格没空格而判成不一致。
    """
    assert pretty_path("包装>纸类包装容器>纸盒") == "包装 > 纸类包装容器 > 纸盒"
    assert pretty_path(" 包装 >  纸类包装容器 > 纸盒 ") == "包装 > 纸类包装容器 > 纸盒"
    assert pretty_path("包装＞纸类包装容器＞纸盒") == "包装 > 纸类包装容器 > 纸盒"
    # 比对键忽略空格与全角
    assert path_key("包装 > 纸类包装容器 > 纸盒") == path_key("包装>纸类包装容器>纸盒")
    assert path_key("包装＞纸盒") == path_key("包装 > 纸盒")
    assert leaf_of("包装 > 纸类包装容器 > 纸盒") == "纸盒"
    assert pretty_path("") == ""
    assert leaf_of("") == ""


def test_cache_round_trips_and_ignores_a_corrupt_file(tmp_path):
    path = tmp_path / "categories.json"
    cache = _Cache(path)
    cache.put("纸盒", {"items": [{"path": "包装 > 纸类包装容器 > 纸盒"}],
                       "common": ["纸袋"], "notes": []})

    assert _Cache(path).get("纸盒")["items"][0]["path"] == "包装 > 纸类包装容器 > 纸盒"
    assert _Cache(path).all_paths()[0]["path"] == "包装 > 纸类包装容器 > 纸盒"

    # 文件坏了不能让整个界面起不来：当作没有缓存
    path.write_text("{ 这不是 JSON", encoding="utf-8")
    assert _Cache(path).get("纸盒") is None


def test_search_without_a_keyword_returns_only_what_we_already_have(tmp_path):
    """空关键词不该去开浏览器 —— 那会让人以为界面卡住了。"""
    source = CategorySource(Settings(tmp_path))
    result = source.search("")
    assert result["items"] == []
    assert result["cached"] is True
    # 端口没配时不假装能查
    offline = source.search("纸盒")
    assert offline["items"] == []
    assert any("调试端口" in note for note in offline["notes"])


# ------------------------------------------------------------------ 标题

def _assist_with_reply(tmp_path: Path, reply: str, *, key: str | None = "k") -> TitleAssist:
    """把模型换掉：这里要测的是**我们**怎么处理模型返回，不是模型本身。"""
    assist = TitleAssist(Settings(tmp_path, key=key))

    class FakeCompletions:
        def create(self, **kwargs):
            FakeCompletions.last = kwargs

            class Message:
                content = reply

            class Choice:
                message = Message()

            class Usage:
                prompt_tokens, completion_tokens = 10, 20

            class Response:
                choices = [Choice()]
                usage = Usage()

            return Response()

    class FakeClient:
        chat = type("C", (), {"completions": FakeCompletions()})()

    assist._client = FakeClient()
    return assist


def test_polish_returns_candidates_with_reasons_and_never_fills_the_form(tmp_path):
    reply = json.dumps({"candidates": [
        {"title": "3C数码包装盒定制 源头工厂", "reason": "依据资料里的工厂与品类"},
    ]}, ensure_ascii=False)
    assist = _assist_with_reply(tmp_path, reply)

    result = assist.polish(title="3C数码盒", facts={"category": "包装 > 纸类包装容器 > 纸盒"})
    assert result["mode"] == "polish"
    assert result["candidates"][0]["title"] == "3C数码包装盒定制 源头工厂"
    assert result["candidates"][0]["reason"]
    assert result["candidates"][0]["over_limit"] is False
    # 建议就是建议：接口只把它交出来，谁都不许替用户写进表单
    assert "不会自动填进表单" in "；".join(result["notes"])


def test_an_over_long_title_is_flagged_not_silently_trimmed(tmp_path):
    """超长要**标出来**。偷偷截断最坏：用户以为拿到的是完整标题。"""
    long_title = "长" * (MAX_TITLE_CHARS + 5)
    assist = _assist_with_reply(
        tmp_path, json.dumps({"candidates": [{"title": long_title, "reason": "x"}]},
                             ensure_ascii=False))
    candidate = assist.polish(title="t")["candidates"][0]
    assert candidate["chars"] == len(long_title)
    assert candidate["over_limit"] is True
    assert candidate["title"] == long_title, "不许在返回里就把字砍掉"


def test_model_reply_that_is_not_json_fails_loudly(tmp_path):
    assist = _assist_with_reply(tmp_path, "我觉得原标题挺好的，不用改。")
    with pytest.raises(ListingBridgeError) as error:
        assist.polish(title="3C数码盒")
    assert error.value.code == "model_reply_unusable"
    assert "不能解析" in str(error.value) or "无法解析" in str(error.value)


def test_json_wrapped_in_markdown_fences_is_still_accepted(tmp_path):
    """模型经常带 ```json 围栏 —— 这是可预期的偏差，兼容掉，别报错。"""
    fenced = '```json\n{"candidates":[{"title":"纸盒定制","reason":"r"}]}\n```'
    assist = _assist_with_reply(tmp_path, fenced)
    assert assist.polish(title="t")["candidates"][0]["title"] == "纸盒定制"
    assert _parse_json('前言 {"a":1} 后语') == {"a": 1}


def test_thinking_is_disabled_and_images_are_bounded(tmp_path):
    """关掉思考链：实测一次识图会烧掉 7700+ completion tokens（是结果的十倍）。"""
    assist = _assist_with_reply(tmp_path, json.dumps({"candidates": []}))
    assist.polish(title="t")
    last = assist._client.chat.completions.last
    assert last["extra_body"] == {"thinking": {"type": "disabled"}}
    assert last["max_tokens"] <= 1000


def test_missing_model_key_is_reported_not_silently_ignored(tmp_path):
    assist = TitleAssist(Settings(tmp_path, key=None))
    ok, reason = assist.available()
    assert ok is False
    assert "ARK_API_KEY" in reason
    with pytest.raises(ListingBridgeError) as error:
        assist.polish(title="t")
    assert error.value.status_code == 503


def test_vision_without_an_image_says_what_to_do_first(tmp_path):
    assist = _assist_with_reply(tmp_path, json.dumps({"candidates": []}))
    with pytest.raises(ListingBridgeError) as error:
        assist.from_images(image_paths=[])
    assert error.value.code == "no_image"
    assert "先上传" in str(error.value)


# ------------------------------------------------------- 平台绑定：读已打开的草稿
#
# 这一段全部用假的 targets 与假的 CDP 会话，**不开真浏览器**。
# 真机行为（页面上到底返回什么）由 read_draft_state.py 那种探针负责。

_TITLE = "测试草稿标题"


class _PortSettings:
    def __init__(self, port: int) -> None:
        self.listing_browser_cdp_port = port


class _FakeSession:
    """假 CDP 会话：ws://hang 那条模拟"页面卡住、evaluate 超时"。"""

    opened: list[str] = []

    def __init__(self, ws_url: str, timeout: float | None = None) -> None:
        self.ws_url = ws_url
        _FakeSession.opened.append(ws_url)

    def evaluate(self, expression: str, *args, **kwargs):
        if self.ws_url.endswith("hang"):
            raise listing_draft_binding.cdp.CdpError("Runtime.evaluate 超时")
        if "location.href" in expression:
            return {
                "url": "https://offer-new.1688.com/popular/publish.htm?draftId=abc123",
                "draft_id": "abc123",
                # 保存过草稿的页面上 url 里没有 catId —— 这是常态，不是故障。
                "category_id": None,
                "category_name": "包装纸类包装容器纸盒",
                "ready": "complete",
            }
        return _TITLE

    def close(self) -> None:
        pass


def _targets() -> list[dict]:
    base = "https://offer-new.1688.com"
    return [
        {"type": "page", "url": f"{base}/popular/publish.htm?draftId=abc123",
         "webSocketDebuggerUrl": "ws://ok"},
        # 「修改类目」留下的空白表单页：带 draftId 也带 catId，但不能用来写。
        {"type": "page", "url": f"{base}/industry/publish.htm?catId=999&draftId=abc123&operator=new",
         "webSocketDebuggerUrl": "ws://dirty"},
        # 没有任何草稿号的发布页（新建流程中）。
        {"type": "page", "url": f"{base}/publish.htm", "webSocketDebuggerUrl": "ws://nodraft"},
        # 卡住的页：地址里有草稿号，但 DOM 读不出来。
        {"type": "page", "url": f"{base}/popular/publish.htm?draftId=hung1",
         "webSocketDebuggerUrl": "ws://hang"},
        # 非 page 的目标要被忽略，否则会把 worker 当成草稿页。
        {"type": "service_worker", "url": f"{base}/popular/publish.htm?draftId=zzz",
         "webSocketDebuggerUrl": "ws://sw"},
    ]


def _reader(monkeypatch, port: int = 9222) -> DraftBindingReader:
    _FakeSession.opened = []
    monkeypatch.setattr(listing_draft_binding.cdp, "list_targets",
                        lambda p, timeout=3.0: _targets())
    monkeypatch.setattr(listing_draft_binding.cdp, "CdpSession", _FakeSession)
    return DraftBindingReader(_PortSettings(port))


def test_draft_binding_reads_the_open_draft_without_opening_anything(monkeypatch):
    """核心断言：三个值读对了，而且**不该连的页一个都没连**。"""
    result = _reader(monkeypatch).read()

    assert result["browser_available"] is True
    assert len(result["items"]) == 4  # service_worker 不在里面

    good = result["items"][0]
    assert good["draft_id"] == "abc123"
    assert good["category_name"] == "包装纸类包装容器纸盒"
    assert good["title"] == _TITLE
    assert good["usable"] is True
    assert good["note"] == ""

    # operator=new 的页：不连、标不可用，但仍然带上地址里那点信息（不可信，仅供参考）。
    dirty = result["items"][1]
    assert dirty["usable"] is False
    assert dirty["note"] == _OPERATOR_NEW_NOTE
    assert dirty["category_id"] == "999"
    assert dirty["category_name"] is None

    # 没有草稿号的页：不连，直接说清它不是草稿。
    nodraft = result["items"][2]
    assert nodraft["usable"] is False
    assert nodraft["note"] == _NO_DRAFT_NOTE
    assert nodraft["draft_id"] is None

    # 卡住的页：DOM 读不出来，但草稿号是从地址来的、是真的 —— 降级给出，不算失败。
    hung = result["items"][3]
    assert hung["usable"] is True
    assert hung["draft_id"] == "hung1"
    assert hung["category_name"] is None
    assert hung["note"] == _PROBE_FAILED_NOTE

    assert result["usable_count"] == 2
    # 只有"干净草稿页"和"卡住的页"该被连；另外两个连一次都是浪费。
    assert sorted(_FakeSession.opened) == ["ws://hang", "ws://ok"]


def test_draft_binding_without_a_browser_says_so_instead_of_failing(monkeypatch):
    """端口没开是**用法问题**，不是故障：给一句人能看懂的说明，不抛异常、不 500。"""
    monkeypatch.setattr(listing_draft_binding.cdp, "list_targets",
                        lambda p, timeout=3.0: pytest.fail("端口为 0 时不该去连浏览器"))
    result = DraftBindingReader(_PortSettings(0)).read()
    assert result["browser_available"] is False
    assert result["items"] == []
    assert "调试端口为 0" in result["notes"][0]


def test_draft_binding_when_chrome_is_unreachable(monkeypatch):
    def boom(port, timeout=3.0):
        raise listing_draft_binding.cdp.CdpError("连接被拒绝")

    monkeypatch.setattr(listing_draft_binding.cdp, "list_targets", boom)
    result = DraftBindingReader(_PortSettings(9222)).read()
    assert result["browser_available"] is False
    assert "连不上本机调试端口 9222" in result["notes"][0]


def test_draft_binding_with_no_form_open_tells_the_user_what_to_do(monkeypatch):
    """一个发布页都没开时，说明里要写清"先打开哪一页"，而不是一句"没有"。"""
    monkeypatch.setattr(listing_draft_binding.cdp, "list_targets",
                        lambda p, timeout=3.0: [{"type": "page",
                                                 "url": "https://www.1688.com/"}])
    result = DraftBindingReader(_PortSettings(9222)).read()
    assert result["browser_available"] is True
    assert result["items"] == []
    assert "先在 Chrome 里打开" in result["notes"][0]

"""从**已经打开的**草稿页上读出「平台绑定」需要的那三个值。

上传页要求用户填：目标草稿编号 / 平台类目编号 / 平台类目名称。
这三个值的源头本来就是那条草稿页 —— 但从地址栏里抠 `6aa66093e4b0b49e2e8873c4`
这样的串，少一位就是一个不存在的草稿，而且看不出抠错了。

这个模块只做一件事：**在当前开着的 Chrome 里找到草稿页，把这三个值读出来**。

几条刻意的边界：

* **不开新页、不导航、不刷新、不写任何东西。** 它只读页面上已经存在的东西，读完就断开。
  页面被别人打开着、正在编辑，也不受它影响。
* **类目编号常常读不到，这不是故障。** 平台在草稿保存后会跳转，顺手把地址里的
  `catId` 洗掉（实测：同一条草稿先是带 `catId=1033008`，过一阵再看就只剩 `draftId`）。
  读不到就返回 `None`，让界面留空 —— 后端契约里这个字段本来就可空，
  而**猜一个编号比留空危险得多**。
* **类目路径从页面上读**，它一直都在（地址里没有 catId 时尤其重要）。
  读出来是连着的 `包装纸类包装容器纸盒`（分隔符被 CSS 吃掉），
  与资料里的 `包装 > 纸类包装容器 > 纸盒` 相比时执行器会做归一化，不会误报。
* **带 `operator=new` 的页一律标不可用**：那是「修改类目」留下的空白新建表单，
  地址里就算带着 draftId 和 catId 也不能用来写入（那些值对应的是"准备改成什么"，
  不是草稿现在是什么）。
* **能不进页面就不进。** 草稿号与类目编号都在地址里，直接从 URL 取；
  只有类目路径和标题必须读 DOM。所以两类页是**不连 CDP 的**：
  带 `operator=new` 的、以及地址里没有 draftId 的（它压根不是已保存的草稿）。
  这一条不只是省时间 —— 实测有页面会 `Runtime.evaluate 超时`（卡住的页），
  每多连一个页就多一次干等。
"""
from __future__ import annotations

import re
from typing import Any

from app.services.listing_browser import cdp
from app.services.listing_browser.drivers import PAGE_FACTS, TITLE_FINDER

# 只认发布表单页。草稿箱列表页将来若要做「列出我的草稿」是另一件事，
# 那个要解析列表 DOM，不在这个只读接口的范围里。
FORM_URL_MARK = "publish.htm"

# 读 DOM 的超时。正常页是毫秒级；实测卡住的页会一直不返回，
# 所以宁可短一点、把它当成"读不出来"如实报出来，也不要让用户对着按钮干等。
PROBE_TIMEOUT = 6.0

_DRAFT_IN_URL = re.compile(r"draftId=([0-9a-zA-Z]+)")
_CAT_IN_URL = re.compile(r"catId=(\d+)")

_OPERATOR_NEW_NOTE = (
    "这一页带 operator=new，是「修改类目」留下的空白表单页（看着像草稿，其实是新建）。"
    "它的编号不能用来写入，请改用草稿箱里那条草稿的地址。"
)
_NO_DRAFT_NOTE = "这一页的地址里没有草稿编号，不是已保存的草稿。"
_PROBE_FAILED_NOTE = (
    "这一页没读出来（可能卡住了），只从地址里取到了草稿编号。"
    "类目名称可以自己填，或者到那个页面上按一次重载再试。"
)


class DraftBindingReader:
    """读「已打开的草稿页」上的绑定信息。"""

    def __init__(self, settings) -> None:
        self.settings = settings
        self.port = int(getattr(settings, "listing_browser_cdp_port", 0) or 0)

    # ------------------------------------------------------------------ 对外
    def read(self) -> dict[str, Any]:
        if self.port <= 0:
            return self._empty(
                "浏览器执行器没启用（调试端口为 0），读不到草稿页。"
                "打开 Chrome 调试端口后重试，或直接从地址栏复制草稿编号。"
            )

        try:
            targets = cdp.list_targets(self.port)
        except cdp.CdpError as error:
            return self._empty(
                f"连不上本机调试端口 {self.port}（{error}）。"
                "确认带调试端口的 Chrome 已经打开后再试。"
            )

        pages = [
            target for target in targets
            if target.get("type") == "page" and FORM_URL_MARK in str(target.get("url") or "")
        ]
        items = [self._read_page(target) for target in pages]
        usable = [item for item in items if item["usable"]]

        notes: list[str] = []
        if not pages:
            notes.append(
                "没有找到已打开的发布页。请先在 Chrome 里打开草稿箱里的那条草稿"
                "（地址形如 publish.htm?draftId=…），再点这个按钮。"
            )
        elif not usable:
            notes.append(
                "打开的发布页里没有可用的草稿：都要么没有草稿编号、要么带 operator=new。"
            )

        return {
            "browser_available": True,
            "port": self.port,
            "items": items,
            "usable_count": len(usable),
            "notes": notes,
        }

    # ------------------------------------------------------------------ 内部
    def _empty(self, note: str) -> dict[str, Any]:
        return {
            "browser_available": False,
            "port": self.port,
            "items": [],
            "usable_count": 0,
            "notes": [note],
        }

    def _read_page(self, target: dict) -> dict[str, Any]:
        """读一个标签页。读不动也照样给出地址里能拿到的部分。"""
        url = str(target.get("url") or "")
        draft_in_url = _DRAFT_IN_URL.search(url)
        cat_in_url = _CAT_IN_URL.search(url)
        draft_id = draft_in_url.group(1) if draft_in_url else None
        category_id = cat_in_url.group(1) if cat_in_url else None
        dirty = "operator=new" in url

        base = {
            "draft_id": draft_id,
            "category_id": category_id,
            "category_name": None,
            "title": None,
            "url": url,
            "ready": None,
        }

        if dirty:
            return {**base, "usable": False, "note": _OPERATOR_NEW_NOTE}
        if not draft_id:
            return {**base, "usable": False, "note": _NO_DRAFT_NOTE}

        facts, title = self._probe(target.get("webSocketDebuggerUrl"))
        if facts is None:
            # 页面读不动，但草稿编号是从地址里来的，那是真的 —— 照样给他用。
            return {**base, "usable": True, "note": _PROBE_FAILED_NOTE}

        return {
            **base,
            "draft_id": facts.get("draft_id") or draft_id,
            "category_id": facts.get("category_id") or category_id,
            "category_name": facts.get("category_name"),
            "title": title,
            "ready": facts.get("ready"),
            "usable": True,
            "note": "" if facts.get("category_name") else "页面没显示类目路径，类目名称请自己填。",
        }

    def _probe(self, debugger: str | None) -> tuple[dict | None, str | None]:
        """连上去读 DOM。返回 (facts, title)，读不动时 facts 为 None。"""
        if not debugger:
            return None, None
        session: cdp.CdpSession | None = None
        try:
            session = cdp.CdpSession(debugger, timeout=PROBE_TIMEOUT)
            facts = session.evaluate(PAGE_FACTS)
            title: str | None = None
            try:
                title = session.evaluate(
                    f"(() => {{ const el = ({TITLE_FINDER}); return el ? String(el.value || '') : null; }})()"
                )
            except cdp.CdpError:
                # 标题只是用来让用户认出"是哪条草稿"，读不到不影响三个值。
                pass
        except cdp.CdpError:
            return None, None
        finally:
            if session is not None:
                session.close()
        if not isinstance(facts, dict):
            return None, None
        return facts, (str(title or "").strip() or None)

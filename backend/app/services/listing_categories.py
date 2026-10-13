"""平台类目：只从 1688 自己那儿取，不让用户手打。

**为什么不让手打**：类目是一串层级路径（`包装 > 纸类包装容器 > 纸盒`），
用户凭记忆敲，敲错一个词就是另一个类目 —— 而类目决定平台渲染哪套发布表单、
有哪些必填项。写错了不是"提示一下"能补救的，是整套表单都要重来。
所以这里的做法是：**把平台的类目搜索页当成数据源**，
用户输关键词 → 平台给出真实路径 → 用户从这些路径里选。

实测（2026-09-15）：在 `offer-new.1688.com/select.htm` 的「类目搜索」框里输关键词回车，
结果区 `.search-select-item` 直接给出**完整路径**，并按一级类目
（`.search-select-row`）分好组。所以只要读这两层就够了，不需要自己爬类目树。

网络慢、会话失效、页面改版都会让搜索失败 —— 所以：
  * 结果**落盘缓存**（同一个关键词第二次就是本地读，不再开浏览器）；
  * 失败时返回 `notes` 说明原因，并把缓存里的旧值一起给出去，而不是抛一个空结果。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from app.services.listing_browser import cdp
from app.services.listing_browser.drivers import NEW_PAGE_READY, NEW_PRODUCT_URL

# 搜索结果区：每个 `.search-select-row` 是一个一级类目分组，
# 组里的 `.search-select-item` 是完整路径（形如 `包装>纸类包装容器>纸盒`）。
SEARCH_RESULTS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const panels = [...document.querySelectorAll('.search-select')];
  const rows = [];
  for (const panel of panels) {
    for (const row of panel.querySelectorAll('.search-select-row')) {
      const label = row.querySelector('p');
      const top = label ? norm(label.innerText).replace(/[:：]\s*$/, '') : '';
      const items = [...row.querySelectorAll('.search-select-item')]
        .map(el => norm(el.innerText)).filter(Boolean);
      if (items.length) rows.push({top, paths: items});
    }
  }
  const common = [...document.querySelectorAll('a.recommand-cat')]
    .map(el => norm(el.innerText)).filter(Boolean);
  const picked = (document.body.innerText || '')
    .replace(/\s+/g, '').match(/已选类目[:：]?([^修]{2,60})/);
  return {rows, common, resolved: picked ? picked[1] : null};
})()
"""

SEARCH_BOX = "document.querySelector('input[placeholder*=\"类目搜索\"]')"

# 全类目树（`.next-cascader` 的每一列）。搜索不可用时的兜底：
# 至少能让用户从平台的一级/二级/三级名字里挑，而不是凭空打。
CASCADER = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const menus = [...document.querySelectorAll('.next-cascader-menu')];
  return menus.map(menu => [...menu.querySelectorAll('li')]
    .map(el => norm(el.innerText)).filter(Boolean));
})()
"""


class _Cache:
    """关键词 → 平台返回的路径。落盘，跨重启仍然有用。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def get(self, key: str) -> dict | None:
        with self._lock:
            return self._data.get(key)

    def put(self, key: str, value: dict) -> None:
        with self._lock:
            self._data[key] = value
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass  # 缓存写不进去不该影响这一次的结果

    def all_paths(self) -> list[dict]:
        with self._lock:
            out: list[dict] = []
            seen: set[str] = set()
            for entry in self._data.values():
                for item in entry.get("items") or []:
                    if item["path"] not in seen:
                        seen.add(item["path"])
                        out.append(item)
            return out


def pretty_path(raw: str) -> str:
    """`包装>纸类包装容器>纸盒` → `包装 > 纸类包装容器 > 纸盒`。

    平台用 `>` 连着给，人读起来费劲；统一成带空格的写法**只用于展示**，
    存下来比对时用 `path_key()` 归一。
    """
    parts = [part.strip() for part in str(raw or "").replace("＞", ">").split(">")]
    return " > ".join(part for part in parts if part)


def path_key(path: str) -> str:
    """路径的比对键：去掉空格与全角符号差异。"""
    return "".join(str(path or "").replace("＞", ">").split())


def leaf_of(path: str) -> str:
    parts = [part.strip() for part in str(path or "").split(">")]
    return parts[-1] if parts else ""


class CategorySource:
    """把平台的类目搜索包成"可选路径列表"。"""

    def __init__(self, settings) -> None:
        self.settings = settings
        self.port = int(getattr(settings, "listing_browser_cdp_port", 0) or 0)
        storage = Path(getattr(settings, "storage_dir", Path(".")))
        self.cache = _Cache(storage / "listing-categories.json")

    def _close_quietly(self, target_id: str) -> None:
        """关掉自己开出来的页，**带重试**，并且**先接管对话框**。

        两个坑叠在一起：

          * 在类目搜索框里按回车会让平台**自动选中**类目并开始导航，这一页就
            从"类目选择页"变成"发布表单页"；关页请求赶在导航中间发出去会被丢掉。
          * 发布表单页有 **beforeunload 拦截**（"确定要离开吗"）。不接管那个对话框，
            关页请求会被浏览器自己取消 —— 表现成"关了，但页还在"。
            这正是仓库里早就记过的那个坑，这里踩到了同一个。

        所以顺序是：先连上去把对话框接管掉，再关；关完**核实**页真的不在了。
        """
        for _ in range(3):
            try:
                target = next((item for item in cdp.list_targets(self.port)
                               if item.get("id") == target_id), None)
                if target is None:
                    return
                debugger = target.get("webSocketDebuggerUrl")
                if debugger:
                    stopper = cdp.CdpSession(debugger, timeout=10.0)
                    try:
                        stopper.auto_accept_dialogs()
                        stopper.send("Target.closeTarget", {"targetId": target_id},
                                     timeout=8)
                    finally:
                        stopper.close()
                import urllib.request

                with urllib.request.urlopen(
                        f"http://127.0.0.1:{self.port}/json/close/{target_id}",
                        timeout=8) as response:
                    response.read()
            except Exception:  # noqa: BLE001 - 关不掉不该影响查类目的结果
                pass
            time.sleep(0.5)
            if not any(item.get("id") == target_id
                       for item in cdp.list_targets(self.port)):
                return

    # ------------------------------------------------------------------ 读
    def cached(self) -> list[dict]:
        return self.cache.all_paths()

    def search(self, keyword: str, *, timeout: float = 90.0) -> dict:
        """搜一个关键词，返回平台给出的完整路径。

        命中缓存就直接返回（并标 `cached`）：搜索要开浏览器、要等渲染，
        而同一个词的结果几乎不会变 —— 让人在界面上等十秒是不必要的。
        """
        keyword = str(keyword or "").strip()
        if not keyword:
            return {"items": self.cached(), "cached": True, "notes": []}
        hit = self.cache.get(keyword)
        if hit:
            return {"items": hit.get("items") or [], "common": hit.get("common") or [],
                    "cached": True, "notes": hit.get("notes") or []}

        if not self.port:
            return {"items": [], "cached": False,
                    "notes": ["没有配置 Chrome 调试端口，无法从平台查类目"]}

        result = self._search_via_page(keyword, timeout=timeout)
        if result["items"]:
            self.cache.put(keyword, result)
        return result

    def _search_via_page(self, keyword: str, *, timeout: float) -> dict:
        session = None
        opened: dict | None = None
        # 搜索前先记下"本来就有哪些页"。收尾时只关**这次新出现**的页 ——
        # 这样绝不会碰到用户自己在用的标签页。实测：在平台的类目搜索框里回车，
        # 页面会导航到发布表单（有时还会另开一个页），只关"自己开的那一个"会漏。
        before = {item.get("id") for item in cdp.list_targets(self.port)}
        try:
            # 先看有没有现成的选择页（人工/上一轮留下的），没有才自己开一个。
            try:
                _target, session = cdp.pick_healthy_page(
                    self.port, "select.htm", NEW_PAGE_READY, timeout=8.0)
            except cdp.CdpError:
                session = None
                opened = cdp.open_tab(self.port, NEW_PRODUCT_URL)
                session = cdp.CdpSession(opened["webSocketDebuggerUrl"], timeout=20.0)
                session.auto_accept_dialogs()
                deadline = time.time() + 60
                while time.time() < deadline:
                    try:
                        if session.evaluate(NEW_PAGE_READY):
                            break
                    except cdp.CdpError:
                        pass
                    time.sleep(1.0)
                else:
                    return {"items": [], "cached": False,
                            "notes": ["类目选择页 60 秒内没渲染出来"]}

            # 后台标签页里坐标点击不生效，搜索框要点，所以先提到前台。
            try:
                session.send("Page.bringToFront", timeout=8)
                time.sleep(0.6)
            except cdp.CdpError:
                pass

            box = cdp.element_center(session, SEARCH_BOX)
            session.click(box["x"], box["y"])
            time.sleep(0.6)
            session.type_text(keyword)
            time.sleep(0.3)
            for kind in ("rawKeyDown", "keyUp"):
                session.send("Input.dispatchKeyEvent", {
                    "type": kind, "key": "Enter", "code": "Enter",
                    "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})

            deadline = time.time() + timeout
            payload: dict = {}
            while time.time() < deadline:
                payload = session.evaluate(SEARCH_RESULTS) or {}
                if payload.get("rows"):
                    break
                time.sleep(1.0)

            notes: list[str] = []
            items: list[dict] = []
            seen: set[str] = set()

            def add(raw_path: str, top: str, source: str) -> None:
                path = pretty_path(raw_path)
                key = path_key(path)
                if not path or key in seen:
                    return
                seen.add(key)
                items.append({
                    "path": path,
                    "leaf": leaf_of(path),
                    "top": top or (path.split(" > ")[0] if " > " in path else ""),
                    "depth": len([p for p in path.split(" > ") if p]),
                    "source": source,
                })

            for row in payload.get("rows") or []:
                for raw in row.get("paths") or []:
                    add(raw, str(row.get("top") or ""), "platform_search")

            # 常用类目**只有末级名字，没有完整路径**（平台上它就是按名字存的历史记录）。
            # 所以它不能进可选列表：让人选一个"看起来像路径、其实不是"的值，
            # 正好是这次要消灭的那类错误。单独给出去当提示。
            common = [str(name) for name in (payload.get("common") or []) if str(name).strip()]

            if not items:
                notes.append(
                    f"平台没有返回「{keyword}」的完整类目路径（可能这个词不存在，"
                    f"或者它属于平台上没有收录的类目）")
            if common:
                notes.append(
                    "平台常用类目里还有："
                    + "、".join(common)
                    + "。这些只有名字、没有完整路径，所以不放进下拉；"
                    "要用它们请以平台实际打开的表单为准")

            return {"items": items, "common": common, "cached": False, "notes": notes,
                    "resolved": pretty_path(payload.get("resolved") or "")}
        except cdp.CdpError as error:
            return {"items": [], "cached": False,
                    "notes": [f"查类目失败：{error}"]}
        finally:
            if session is not None:
                session.close()
            if opened is not None:
                self._close_quietly(opened["id"])
            # 顺手把这次搜索**新开出来的**页也关掉（平台自己另开的那个）。
            # 判据是"搜索前不存在、现在存在"，不是按 URL 猜 ——
            # 按 URL 猜会误伤用户自己打开的同类页面。
            for item in cdp.list_targets(self.port):
                if item.get("type") != "page" or item.get("id") in before:
                    continue
                url = str(item.get("url") or "")
                if "select.htm" in url or "cat-selection" in url:
                    self._close_quietly(item["id"])

    # ------------------------------------------------------------ 全类目树
    def tree(self) -> dict:
        """读取平台的全类目级联列（兜底用）。

        搜索要一个已知的关键词才好用；有时用户连关键词都不知道该写什么，
        这时把平台自己的类目列给他看，总比让他凭空打一串路径强。
        """
        if not self.port:
            return {"columns": [], "notes": ["没有配置 Chrome 调试端口"]}
        session = None
        opened = None
        try:
            try:
                _target, session = cdp.pick_healthy_page(
                    self.port, "select.htm", NEW_PAGE_READY, timeout=8.0)
            except cdp.CdpError:
                opened = cdp.open_tab(self.port, NEW_PRODUCT_URL)
                session = cdp.CdpSession(opened["webSocketDebuggerUrl"], timeout=20.0)
                session.auto_accept_dialogs()
                deadline = time.time() + 60
                while time.time() < deadline:
                    try:
                        if session.evaluate(NEW_PAGE_READY):
                            break
                    except cdp.CdpError:
                        pass
                    time.sleep(1.0)
            columns = session.evaluate(CASCADER) or []
            return {"columns": columns, "notes": []}
        except cdp.CdpError as error:
            return {"columns": [], "notes": [f"读取类目树失败：{error}"]}
        finally:
            if session is not None:
                session.close()
            if opened is not None:
                self._close_quietly(opened["id"])


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

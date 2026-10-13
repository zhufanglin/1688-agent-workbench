"""侦察（续）：价格阶梯能不能加行；发货时间那一栏有哪些可选值。

只读 + 一次打开下拉（用 Esc 收掉）。不填、不保存、不发布。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402

PORT = 9222
CATEGORY = "包装 > 纸类包装容器 > 纸盒"

# 找"加一行"的入口：1688 的这类表格通常是个 + 图标或"添加"链接
ADD_ROW = """
(() => {
  const out = {candidates: [], price_table: null, delivery_table: null};
  const signal = el => {
    const cls = String(el.className || '');
    const title = el.getAttribute('title') || '';
    const aria = el.getAttribute('aria-label') || '';
    const text = (el.textContent || '').replace(/\\s+/g, '').trim();
    return /add|plus|insert/i.test(cls + title + aria) || /^[+＋]$/.test(text)
        || /添加|新增/.test(text);
  };
  const near = table => {
    const found = [];
    let box = table;
    for (let k = 0; k < 4 && box && box.parentElement; k++) box = box.parentElement;
    if (!box) return found;
    for (const el of box.querySelectorAll('a,button,span,i,div,svg')) {
      if (!signal(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.width <= 0 || r.width > 200 || r.height > 44) continue;
      const text = (el.textContent || '').replace(/\\s+/g, '').trim();
      found.push({tag: el.tagName.toLowerCase(),
                  cls: String(el.className || '').slice(0, 40),
                  title: el.getAttribute('title') || '', text: text.slice(0, 10),
                  x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)});
      if (found.length >= 8) break;
    }
    return found;
  };
  const tables = [...document.querySelectorAll('table')];
  for (const tb of tables) {
    const heads = [...tb.querySelectorAll('th')]
      .map(e => (e.innerText || '').replace(/\\s+/g, '').trim());
    if (heads.includes('单价')) {
      out.price_table = {heads: heads, add: near(tb), row_count: tb.querySelectorAll('tbody tr').length};
    }
    if (heads.includes('发货时间')) {
      out.delivery_table = {heads: heads, add: near(tb),
                            row_count: tb.querySelectorAll('tbody tr').length};
    }
  }
  return out;
})()
"""

DELIVERY_OPTIONS = """
(() => {
  const table = [...document.querySelectorAll('table')]
    .find(tb => [...tb.querySelectorAll('th')].some(th =>
      (th.innerText || '').includes('发货时间')));
  if (!table) return {error: 'no table'};
  const select = table.querySelector('.ant-select, .next-select');
  if (select) {
    const r = select.getBoundingClientRect();
    return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
            current: (select.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 30)};
  }
  return {error: 'no select'};
})()
"""

OPEN_OPTIONS = """
(() => {
  const items = [...document.querySelectorAll('.ant-select-dropdown li, .next-menu-item, li[role=option]')]
    .filter(el => el.getBoundingClientRect().width > 0)
    .map(el => (el.innerText || '').replace(/\\s+/g, ' ').trim())
    .filter(Boolean);
  return items.slice(0, 30);
})()
"""


def wait_until(session, expression, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if session.evaluate(expression):
                return True
        except cdp.CdpError:
            pass
        time.sleep(0.5)
    return False


def main() -> int:
    driver = CdpBrowserDriver(PORT, "probe")
    try:
        driver.open_new_product("现货", CATEGORY)
        session = driver.session
        session.send("Page.bringToFront", timeout=8)
        time.sleep(2.5)

        data = session.evaluate(ADD_ROW, timeout=30) or {}
        print("=== 价格阶梯表 ===")
        print(json.dumps(data.get("price_table"), ensure_ascii=False, indent=2))
        print()
        print("=== 发货时间表 ===")
        print(json.dumps(data.get("delivery_table"), ensure_ascii=False, indent=2))

        print()
        print("=== 发货时间下拉 ===")
        # 用 element_center 取坐标：它会先 scrollIntoView —— 这一栏在页面很靠下，
        # 直接拿 rect 会得到一个视口外的 y，点了没反应。
        finder = ("(() => { const tb = [...document.querySelectorAll('table')]"
                  ".find(t => [...t.querySelectorAll('th')].some(h =>"
                  " (h.innerText || '').includes('发货时间')));"
                  " return tb ? tb.querySelector('.ant-select, .next-select') : null; })()")
        try:
            box = cdp.element_center(session, finder)
        except cdp.CdpError as error:
            print("  找不到发货时间下拉：", error)
            box = None
        if box:
            print("  当前：", session.evaluate(
                "(() => { const tb = [...document.querySelectorAll('table')]"
                ".find(t => [...t.querySelectorAll('th')].some(h =>"
                " (h.innerText || '').includes('发货时间')));"
                " return tb ? (tb.querySelector('.ant-select').innerText || '')"
                ".replace(/\\s+/g,' ').trim() : null; })()"))
            session.click(box["x"], box["y"])
            time.sleep(1.8)
            options = session.evaluate(OPEN_OPTIONS, timeout=20) or []
            print("  可选值：", options)
            for kind in ("rawKeyDown", "keyUp"):
                session.send("Input.dispatchKeyEvent", {
                    "type": kind, "key": "Escape", "code": "Escape",
                    "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27})
            time.sleep(0.8)
        print()
        print("（没填任何字段、没保存）")
    finally:
        driver.close()
        time.sleep(1)
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=8) as r:
            ws = json.load(r)["webSocketDebuggerUrl"]
        browser = cdp.CdpSession(ws, timeout=10)
        for tab in cdp.list_targets(PORT):
            url = tab.get("url") or ""
            if tab.get("type") == "page" and "publish.htm" in url \
                    and "draftId=" not in url and "6aa66093" not in url:
                browser.send("Target.closeTarget", {"targetId": tab["id"]}, timeout=10)
                print("\n已关掉这次开的表单页", tab["id"][:8])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

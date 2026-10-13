"""机制验证：在纸盒现货表单上填价格阶梯（一档 + 加一行填第二档），读回核对。

**不保存、不发布** —— 改动只在未保存的表单里，关掉标签页即丢弃。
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

PRICE_TABLE = """
(() => [...document.querySelectorAll('table')].find(tb =>
  [...tb.querySelectorAll('th')].some(th => (th.innerText || '').trim() === '单价')))()
"""

ROWS = """
(() => {
  const table = %s;
  if (!table) return {error: 'no table'};
  const rows = [...table.querySelectorAll('tbody tr')].map((tr, index) => {
    const inputs = [...tr.querySelectorAll('input')];
    return {index: index, values: inputs.map(i => i.value),
            placeholders: inputs.map(i => i.placeholder || ''),
            input_count: inputs.length};
  });
  return {rows: rows};
})()
""" % PRICE_TABLE

ADD_ICON = """
(() => {
  const table = %s;
  if (!table) return null;
  const box = table.closest('div') || table;
  return box.querySelector('i.next-icon-add');
})()
""" % PRICE_TABLE


def cell_finder(row_index: int, column: int) -> str:
    """价格阶梯表第 row_index 行的第 column 个输入框（0=购买数量，1=单价）。"""
    return ("(() => { const tb = " + PRICE_TABLE.strip() + ";"
            " if (!tb) return null;"
            f" const tr = tb.querySelectorAll('tbody tr')[{row_index}];"
            " if (!tr) return null;"
            f" return tr.querySelectorAll('input')[{column}] || null; }})()")


def read_rows(session) -> dict:
    return session.evaluate(ROWS, timeout=20) or {}


def fill(session, row_index: int, column: int, value: str, label: str) -> str | None:
    finder = cell_finder(row_index, column)
    box = cdp.element_center(session, finder)
    session.click(box["x"], box["y"])
    session.type_text(value)
    session.tap_tab()
    time.sleep(0.6)
    return session.evaluate(
        f"(() => {{ const el = {finder}; return el ? el.value : null; }})()", timeout=15)


def main() -> int:
    driver = CdpBrowserDriver(PORT, "probe")
    try:
        driver.open_new_product("现货", CATEGORY)
        session = driver.session
        session.send("Page.bringToFront", timeout=8)
        time.sleep(2.5)

        print("=== 填之前 ===")
        print(json.dumps(read_rows(session), ensure_ascii=False))

        print()
        print("=== 第 1 档：购买数量 1000 / 单价 2.80 ===")
        print("  读回 数量 =", repr(fill(session, 0, 0, "1000", "购买数量")))
        print("  读回 单价 =", repr(fill(session, 0, 1, "2.80", "单价")))

        print()
        print("=== 点 + 加一行 ===")
        try:
            box = cdp.element_center(session, ADD_ICON)
            print(f"  + 的位置 ({box['x']:.0f}, {box['y']:.0f})")
            session.click(box["x"], box["y"])
        except cdp.CdpError as error:
            print("  找不到 + ：", error)
        time.sleep(1.5)
        after_add = read_rows(session)
        print("  加行后行数：", len((after_add.get("rows") or [])))
        print(json.dumps(after_add, ensure_ascii=False))

        if len((after_add.get("rows") or [])) >= 2:
            print()
            print("=== 第 2 档：购买数量 5000 / 单价 2.20 ===")
            print("  读回 数量 =", repr(fill(session, 1, 0, "5000", "购买数量")))
            print("  读回 单价 =", repr(fill(session, 1, 1, "2.20", "单价")))

        print()
        print("=== 最终读回 ===")
        print(json.dumps(read_rows(session), ensure_ascii=False, indent=2))
        print()
        print("（没保存、没发布）")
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
                print("已关掉这次开的表单页", tab["id"][:8])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

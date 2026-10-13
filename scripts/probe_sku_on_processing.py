"""在真实的「加工定制」表单上复现 SKU/件重尺那一步的报错，拿到确切堆栈。

只写内存里的表单值（**不保存**），页面上本来也没保存过。
"""
from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.contracts import FieldMapping  # noqa: E402
from app.services.listing_browser.drivers import (  # noqa: E402
    CdpBrowserDriver, column_finder,
)

PORT = 9222


def main() -> int:
    tabs = [t for t in cdp.list_targets(PORT) if t.get("type") == "page"]
    target = next((t for t in tabs if "processing/publish.htm" in (t.get("url") or "")), None)
    if target is None:
        print("没有加工定制表单页")
        return 1

    driver = CdpBrowserDriver(PORT, "probe")
    driver.session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    driver.opened_tab = False
    session = driver.session
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)

        print("=== 逐个看 column_finder 能不能定位 ===")
        for label, header, count in (
            ("单价", "单价", 2), ("可售数量", "可售数量", 3),
            ("长(cm)", "长(cm)", 4), ("重量(g)", "重量(g)", 4),
        ):
            finder = column_finder(header, count)
            found = session.evaluate(f"(() => !!({finder}))()")
            print(f"  {label:<8} header={header!r} 行内框数={count} → 找到={found}")

        print()
        print("=== 页面上所有 th 文本 ===")
        heads = session.evaluate(
            "[...document.querySelectorAll('th')]"
            ".map(e => (e.innerText||'').replace(/\\s+/g,' ').trim())"
            ".filter(t => t && t.length < 24).slice(0, 40)") or []
        for head in heads:
            print("   -", head)

        print()
        print("=== 每张表：列头 + 该行 input 数 ===")
        tables = session.evaluate("""(() => {
          return [...document.querySelectorAll('table')].slice(0, 8).map(tb => ({
            heads: [...tb.querySelectorAll('th')].map(e => (e.innerText||'').replace(/\\s+/g,'').slice(0,16)),
            rows: [...tb.querySelectorAll('tr')].slice(0, 3).map(tr => tr.querySelectorAll('input').length),
          }));
        })()""") or []
        for index, table in enumerate(tables):
            print(f"   表{index + 1}: 列头={table['heads']} 行内框数={table['rows']}")

        mapping = FieldMapping(price="9999.00", stock=1000,
                               length_cm=20, width_cm=15, height_cm=8, weight_g=120)
        print()
        print("=== 真跑 write_sku ===")
        try:
            print("  ", driver.write_sku(mapping))
        except Exception:  # noqa: BLE001
            traceback.print_exc()

        print()
        print("=== 真跑 write_dimensions ===")
        try:
            print("  ", driver.write_dimensions(mapping))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

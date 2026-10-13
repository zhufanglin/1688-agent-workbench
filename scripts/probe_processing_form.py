"""读「加工定制」发布表单的价格 / 库存 / 件重尺区域结构。

现货表单的控件结构我们摸过；这个表单不一样（实测 SKU 那步直接找不到元素）。
只读。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222

DUMP = """
(() => {
  const out = {tables: [], labeled: [], inputs: []};
  for (const table of document.querySelectorAll('table')) {
    const heads = [...table.querySelectorAll('th')].map(th =>
      (th.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 20)).filter(Boolean);
    const rows = [...table.querySelectorAll('tbody tr')].slice(0, 3).map(tr =>
      [...tr.querySelectorAll('input')].map(i => ({ph: (i.placeholder || '').slice(0, 20),
                                                   val: (i.value || '').slice(0, 12)})));
    if (heads.length) out.tables.push({heads: heads, rows: rows});
  }
  // 带标签的输入框（label / 前置文字 + input）
  for (const el of document.querySelectorAll('input')) {
    const r = el.getBoundingClientRect();
    if (r.width < 40) continue;
    let label = null, node = el;
    for (let k = 0; k < 5 && node && node.parentElement; k++) {
      node = node.parentElement;
      const text = (node.innerText || '').replace(/\\s+/g, '').trim();
      if (text && text.length <= 14) { label = text; break; }
    }
    out.inputs.push({label: label, ph: (el.placeholder || '').slice(0, 30),
                     val: (el.value || '').slice(0, 16),
                     type: el.type, w: Math.round(r.width)});
    if (out.inputs.length >= 40) break;
  }
  return out;
})()
"""


def main() -> int:
    tabs = [t for t in cdp.list_targets(PORT) if t.get("type") == "page"]
    target = next((t for t in tabs if "processing/publish.htm" in (t.get("url") or "")), None)
    if target is None:
        print("没找到加工定制表单页")
        return 1
    print("在：", target["id"][:8], (target.get("url") or "")[:100])
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.5)
        data = session.evaluate(DUMP, timeout=25) or {}
        print()
        print("=== 表格 ===")
        print(json.dumps(data.get("tables"), ensure_ascii=False, indent=2)[:2500])
        print()
        print("=== 有标签/提示的输入框 ===")
        for item in data.get("inputs") or []:
            if item.get("val") or item.get("ph"):
                print(f"  标签={str(item.get('label'))[:12]:<14} 提示={item.get('ph')!r:<32} "
                      f"值={item.get('val')!r}")
        print()
        print("主图槽已填：", session.evaluate(
            "[...document.querySelectorAll('.module-picture-cover-wrapper')]"
            ".slice(0,5).filter(s => s.querySelector('img')).length"))
        print("标题：", session.evaluate(
            "(() => { const el = [...document.querySelectorAll('input,textarea')]"
            ".find(e => (e.placeholder || '').includes('产品名称'));"
            " return el ? el.value : null; })()"))
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

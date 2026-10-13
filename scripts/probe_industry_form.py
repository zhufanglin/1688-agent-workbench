"""侦察：纸盒 + 现货那张表单（industry/publish.htm）的价格与数量区域。

只读：打开表单、把结构 dump 出来。**不填字段、不保存、不发布**，用完关掉自己开的页。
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

DUMP = """
(() => {
  const out = {tables: [], switches: [], buttons: [], required: [], inputs: []};

  for (const tb of document.querySelectorAll('table')) {
    const heads = [...tb.querySelectorAll('th')]
      .map(e => (e.innerText || '').replace(/\\s+/g, '').trim()).filter(Boolean);
    if (!heads.length) continue;
    const rows = [...tb.querySelectorAll('tbody tr')].map(tr => {
      const inputs = [...tr.querySelectorAll('input')].map(i => ({
        ph: (i.placeholder || '').slice(0, 18),
        val: (i.value || '').slice(0, 14),
        cls: String(i.className || '').slice(0, 26),
        w: Math.round(i.getBoundingClientRect().width),
      }));
      const btns = [...tr.querySelectorAll('span,button,a')]
        .map(e => (e.textContent || '').replace(/\\s+/g, '').trim())
        .filter(t => t && t.length <= 6 && /添加|删除|移除|复制/.test(t));
      return {inputs: inputs, buttons: btns};
    });
    out.tables.push({heads: heads, row_count: rows.length, rows: rows.slice(0, 4)});
  }

  for (const el of document.querySelectorAll('label')) {
    const text = (el.innerText || '').replace(/\\s+/g, '').trim();
    if (!text || text.length > 14) continue;
    const input = el.querySelector('input');
    out.switches.push({text: text, type: input ? input.type : null,
                       checked: input ? input.checked : null});
    if (out.switches.length >= 24) break;
  }

  for (const el of document.querySelectorAll('button,a,span')) {
    const t = (el.textContent || '').replace(/\\s+/g, '').trim();
    if (!t || t.length > 10) continue;
    if (!/添加|删除|移除|设置|批量|报价/.test(t)) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.width > 220) continue;
    out.buttons.push({text: t, tag: el.tagName.toLowerCase(),
                      x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)});
    if (out.buttons.length >= 20) break;
  }

  const text = (document.body.innerText || '').replace(/\\s+/g, ' ');
  out.required = (text.match(/[“"][^”"]{2,16}[”"]不能为空/g) || [])
    .map(t => t.replace(/[“"”]/g, '')).slice(0, 10);

  for (const el of document.querySelectorAll('input')) {
    const r = el.getBoundingClientRect();
    if (r.width < 50) continue;
    let label = null, node = el;
    for (let k = 0; k < 5 && node && node.parentElement; k++) {
      node = node.parentElement;
      const t = (node.innerText || '').replace(/\\s+/g, '').trim();
      if (t && t.length <= 16) { label = t; break; }
    }
    out.inputs.push({label: label, ph: (el.placeholder || '').slice(0, 24),
                     val: (el.value || '').slice(0, 14)});
    if (out.inputs.length >= 30) break;
  }
  return out;
})()
"""


def main() -> int:
    driver = CdpBrowserDriver(PORT, "probe")
    try:
        print(f"打开：商品类型=现货，类目={CATEGORY}")
        facts = driver.open_new_product("现货", CATEGORY)
        print("  落地：", str(facts.get("url"))[:100])
        session = driver.session
        time.sleep(2.5)

        data = session.evaluate(DUMP, timeout=30) or {}

        print()
        print("=== 表格 ===")
        for index, table in enumerate(data.get("tables") or []):
            print(f"  表{index + 1} 列头={json.dumps(table['heads'], ensure_ascii=False)}"
                  f" 行数={table['row_count']}")
            for row in table["rows"]:
                print(f"      输入框 {json.dumps(row['inputs'], ensure_ascii=False)}"
                      f" 按钮 {row['buttons']}")

        print()
        print("=== 开关 / 单选（前 24）===")
        for item in data.get("switches") or []:
            print(f"  {item['text']:<16} type={item['type']} checked={item['checked']}")

        print()
        print("=== 可点按钮（含 添加/批量/报价）===")
        for item in data.get("buttons") or []:
            print(f"  [{item['text']}] {item['tag']} @({item['x']},{item['y']})")

        print()
        print("=== 页面自己报的必填 ===")
        print(" ", data.get("required"))

        print()
        print("=== 有标签的输入框 ===")
        for item in data.get("inputs") or []:
            print(f"  标签={str(item['label'])[:16]:<18} 提示={item['ph']!r:<26} 值={item['val']!r}")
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
    print("（没填任何字段、没保存、没发布）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

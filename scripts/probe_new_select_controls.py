"""探「新建商品 → 选类目」页上的控件：商品类型、常用类目项、确认类目按钮。

只读：打开、找元素、读坐标与类名，不点击。用完关掉自己的标签页。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

URL = "https://offer-new.1688.com/select.htm"

FIND = """
(() => {
  const pick = (el) => {
    const r = el.getBoundingClientRect();
    return {tag: el.tagName.toLowerCase(), cls: String(el.className || '').slice(0, 44),
            text: (el.textContent || '').replace(/\\s+/g, '').slice(0, 16),
            x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
            w: Math.round(r.width), h: Math.round(r.height)};
  };
  const radios = [...document.querySelectorAll('input[type=radio]')].map(r => {
    const label = r.closest('label') || r.parentElement;
    return {checked: r.checked, name: r.name,
            label: label ? (label.textContent || '').replace(/\\s+/g, '').slice(0, 16) : null,
            outer: String(r.outerHTML).slice(0, 120)};
  });
  const catLinks = [];
  for (const el of document.querySelectorAll('a,li,span,div')) {
    const t = (el.textContent || '').replace(/\\s+/g, '').trim();
    if (t !== '纸盒') continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.width > 200 || r.height <= 0 || r.height > 40) continue;
    catLinks.push(pick(el));
  }
  const confirms = [];
  for (const el of document.querySelectorAll('button,a,span,div')) {
    const t = (el.textContent || '').replace(/\\s+/g, '').trim();
    if (!/确认类目|下一步|确定/.test(t) || t.length > 8) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.width > 260 || r.height <= 0) continue;
    confirms.push(pick(el));
  }
  const search = [...document.querySelectorAll('input')]
    .filter(i => /搜索|类目/.test(i.placeholder || ''))
    .map(i => ({placeholder: i.placeholder, cls: String(i.className || '').slice(0, 40)}));
  return {url: location.href, radios, catLinks: catLinks.slice(0, 4),
          confirms: confirms.slice(0, 6), search};
})()
"""


def main() -> int:
    port = 9222
    target = cdp.open_tab(port, URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        data: dict = {}
        while time.time() < deadline:
            try:
                data = session.evaluate(FIND, timeout=15) or {}
            except cdp.CdpError:
                time.sleep(2)
                continue
            if data.get("radios") or data.get("catLinks"):
                break
            time.sleep(2)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    finally:
        session.close()
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=8) as r:
                ws = json.load(r)["webSocketDebuggerUrl"]
            browser = cdp.CdpSession(ws, timeout=10)
            browser.send("Target.closeTarget", {"targetId": target["id"]}, timeout=10)
            browser.close()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

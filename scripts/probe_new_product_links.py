"""从新建商品出错页上读「返回重选类目 / 发布新的商品」这些入口的真实链接。

只读 href，不点击、不导航人工页面。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

URL = "https://offer-new.1688.com/popular/publish.htm?operator=new"

LINKS = """
(() => {
  const out = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href || '';
    if (/javascript:|^#/.test(href)) continue;
    const text = (a.textContent || '').replace(/\\s+/g, '').trim();
    if (!text) continue;
    out.push({text: text.slice(0, 20), href: href.slice(0, 200)});
    if (out.length >= 40) break;
  }
  return out;
})()
"""


def main() -> int:
    port = 9222
    target = cdp.open_tab(port, URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                body = session.evaluate(
                    "(document.body ? (document.body.innerText||'') : '')", timeout=10)
            except cdp.CdpError:
                time.sleep(2)
                continue
            if body:
                break
            time.sleep(2)
        links = session.evaluate(LINKS, timeout=15) or []
        print("=== 页面上的链接 ===")
        for item in links:
            if any(key in item["text"] for key in ("类目", "商品", "发布", "重选", "管理")):
                print(f"  [{item['text']}]  →  {item['href']}")
        print()
        print("（全部 " + str(len(links)) + " 条）")
    finally:
        session.close()
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=8) as r:
                ws = json.load(r)["webSocketDebuggerUrl"]
            browser = cdp.CdpSession(ws, timeout=10)
            browser.send("Target.closeTarget", {"targetId": target["id"]}, timeout=10)
            browser.close()
        except Exception as error:  # noqa: BLE001
            print("（关页失败：", error, "）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

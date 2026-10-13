"""探「新建商品」的类目选择页：https://offer-new.1688.com/select.htm

只读：打开、读页面结构与类目入口坐标，然后关掉自己的标签页。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

CANDIDATES = [
    "https://offer-new.1688.com/select.htm",
    "https://offer-new.1688.com/select.htm?operator=new&contextPath=%2Fpopular",
]

STATE = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const catItems = [];
  for (const el of document.querySelectorAll('a,li,span,dt,dd,div')) {
    const t = (el.textContent || '').trim();
    if (!t || t.length > 12) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || r.height > 40) continue;
    catItems.push({text: t, tag: el.tagName.toLowerCase(),
                   cls: String(el.className || '').slice(0, 30),
                   x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)});
    if (catItems.length >= 30) break;
  }
  return {
    url: location.href.slice(0, 170),
    title: document.title.slice(0, 50),
    common_cats: /常用类目/.test(text),
    has_confirm: /确认类目/.test(text),
    body: text.slice(0, 300),
    items: catItems,
  };
})()
"""


def main() -> int:
    port = 9222
    for url in CANDIDATES:
        print("=" * 70)
        print("候选：", url)
        target = cdp.open_tab(port, url)
        session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
        try:
            session.auto_accept_dialogs()
            deadline = time.time() + 45
            state: dict = {}
            while time.time() < deadline:
                try:
                    state = session.evaluate(STATE) or {}
                except cdp.CdpError:
                    time.sleep(2)
                    continue
                if state.get("common_cats") or state.get("items"):
                    break
                time.sleep(2)
            print(json.dumps(state, ensure_ascii=False, indent=2)[:2600])
            (PROJECT_ROOT / "artifacts" /
             f"new-select-{CANDIDATES.index(url)}.png").write_bytes(session.screenshot())
        except Exception as error:  # noqa: BLE001
            print("  失败：", type(error).__name__, str(error)[:120])
        finally:
            session.close()
            try:
                import urllib.request
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/json/version", timeout=8) as r:
                    ws = json.load(r)["webSocketDebuggerUrl"]
                browser = cdp.CdpSession(ws, timeout=10)
                browser.send("Target.closeTarget", {"targetId": target["id"]}, timeout=10)
                browser.close()
            except Exception:  # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

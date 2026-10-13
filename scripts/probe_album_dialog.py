"""看清"活着的"弹窗结构（模板那个是 display:none，不能用）。

前三版的教训合起来是一句：**先确认自己看的是哪个元素**。
  v1 直接赋值 → 表单不认；
  v2 `el.click()` → 打开的是隐藏模板（rect 0,0），点在 (0,0) 上；
  v3 真鼠标点了按钮，但按 innerText 精确匹配找不到 live 弹窗里的按钮
     （模板与 live 的 DOM 结构不同）。

本脚本只打印 live 弹窗的完整 HTML，不再猜选择器。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

DUMP = r"""
(() => {
  const all = [...document.querySelectorAll('div,section')];
  const live = all.filter(d => {
    const r = d.getBoundingClientRect();
    const cs = getComputedStyle(d);
    return r.width > 120 && r.height > 60 && cs.display !== 'none'
        && cs.visibility !== 'hidden' && /\u76f8\u518c\u540d\u79f0|\u65b0\u5efa\u76f8\u518c|\u7f16\u8f91\u76f8\u518c/.test(d.innerText || '')
        && (d.innerText || '').length < 400;
  }).slice(0, 3);
  return JSON.stringify({
    liveCount: live.length,
    blocks: live.map(d => ({
      cls: (d.className || '').toString().slice(0, 70),
      w: Math.round(d.getBoundingClientRect().width),
      h: Math.round(d.getBoundingClientRect().height),
      html: d.outerHTML.slice(0, 2000),
    })),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    args = parser.parse_args()

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    picman = [p for p in pages if "picman" in (p.get("url") or "") or "albumList" in (p.get("url") or "")]
    target = picman[0] if picman else cdp.open_tab(args.port, "https://picman.1688.com/")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        time.sleep(6)
        data = json.loads(session.evaluate(DUMP))
        print(f"  页: {(target.get('url') or '')[:110]}")
        print(f"  活着的候选块: {data['liveCount']}")
        for i, block in enumerate(data["blocks"]):
            print(f"\n  --- 块 {i}  cls={block['cls']!r}  {block['w']}×{block['h']}")
            print(f"  {block['html'][:1600]}")
    finally:
        session.close()
        if target not in pages:
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
            except Exception:                                        # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

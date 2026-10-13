"""只读盘点（第五段）：看清相册卡片的真实结构，找到"打开相册"的正确点法。

上一段点了名字所在的 `<span>` 但页面没跳转 —— 要么点错节点，要么它开在新标签页。
不再猜：把卡片的 HTML 打出来。

**只读**：不点删除、不勾选。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

TARGET_NAME = "\u6211\u7684\u76f8\u518c"

DUMP = """
(() => {
  const name = %s;
  const el = [...document.querySelectorAll('*')].find(
    x => (x.innerText || '').trim() === name && x.children.length === 0);
  if (!el) return JSON.stringify({found: false});
  // 往上找到"卡片"那一层（一般 3~5 层内含张数与日期）
  let card = el;
  for (let i = 0; i < 6 && card.parentElement; i++) {
    card = card.parentElement;
    const t = (card.innerText || '');
    if (/\\d+\\s*[（(]\\d+[）)]/.test(t) && /\\d{4}-\\d{2}-\\d{2}/.test(t)) break;
  }
  const anchors = [...card.querySelectorAll('a')].map(a => ({
    text: (a.innerText || '').trim().slice(0, 30),
    href: (a.getAttribute('href') || '').slice(0, 140),
    onclick: (a.getAttribute('onclick') || '').slice(0, 80),
  }));
  return JSON.stringify({
    found: true,
    elTag: el.tagName,
    elCls: (el.className || '').toString().slice(0, 60),
    cardTag: card.tagName,
    cardCls: (card.className || '').toString().slice(0, 70),
    cardText: (card.innerText || '').replace(/\\s+/g, ' ').slice(0, 120),
    anchors,
    cardHTML: card.outerHTML.slice(0, 1400),
  });
})()
""" % json.dumps(TARGET_NAME)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    args = parser.parse_args()

    before = {t["id"] for t in cdp.list_targets(args.port)}
    target = cdp.open_tab(args.port, "https://picman.1688.com/")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        time.sleep(14)
        # 到第 3 页（2019 年的在最后）
        for _ in range(2):
            session.evaluate(
                "(() => { const n = [...document.querySelectorAll('a,button,span,li')]"
                ".find(e => (e.innerText||'').trim() === '下一页'); if (n) n.click(); })()")
            time.sleep(9)

        data = json.loads(session.evaluate(DUMP))
        if not data.get("found"):
            print("  ❌ 这一页没找到该相册名")
            return 1
        print(f"  名字节点: <{data['elTag']}> cls={data['elCls']!r}")
        print(f"  卡片节点: <{data['cardTag']}> cls={data['cardCls']!r}")
        print(f"  卡片文本: {data['cardText']}")
        print(f"  卡片内链接: {data['anchors']}")
        print()
        print("  卡片 HTML（前 1200 字）:")
        print(f"  {data['cardHTML'][:1200]}")

        print()
        after = {t["id"] for t in cdp.list_targets(args.port)}
        fresh = after - before - {target["id"]}
        print(f"  页面上是否另有新标签页: {len(fresh)} 个 {list(fresh)[:3]}")
    finally:
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
        except Exception:                                            # noqa: BLE001
            pass
    print("\n  已关掉自己开的标签页（只读，未做任何删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

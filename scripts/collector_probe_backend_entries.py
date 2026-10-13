"""在**已登录的卖家后台域**里找有没有"找同行 / 竞品"这类入口。

## 为什么查这个

2026-09-16 实测：服务器 IP 打开**买家侧公开前台**（`www.1688.com`）会被直接拒
（落到 `bixi.alicdn.com/punish/...action=deny`，URL 里带 `cloud_ip_bl` —— 云 IP 黑名单）。
但同一会话打开**已登录的卖家后台**（`offer-new.1688.com` 的草稿页）**完全正常**。

所以出路之一就是：**别走前台，走已登录域**。
这个脚本就是去确认后台里到底有没有这种入口 —— 有的话整条链路都干净得多。

## 怎么用

    python scripts/collector_probe_backend_entries.py --port 19222 --dry-run
    python scripts/collector_probe_backend_entries.py --port 19222

## 它做什么、不做什么

**做**：打开卖家工作台首页，把页面上的**链接（文字 + 地址）**全读一遍，
按关键词挑出候选入口（选品 / 竞品 / 同行 / 市场 / 数据 / 生意 / 参谋 / 找货 / 货源 / 商机 / 榜单 / 趋势 / 分析）。

**不做**：**一个都不点。** 不点导航、不点菜单、不点任何按钮。
候选入口是要拿给人看的，不是自己去试的 —— 点进去可能是营销工具、可能要授权、可能触发别的动作。
只读这一页，交给人判断。

**也不关任何标签页**（那是本仓库的既有约定）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.collector.browser import (  # noqa: E402
    RefusedByPlatform,
    find_or_open_tab,
    guard_against_block,
)
from app.services.listing_browser import cdp  # noqa: E402

DEFAULT_URL = "https://work.1688.com/"

# 挑候选入口用的词。**宁可多挑几个给人看**，也不要自己判定"这个肯定是"。
ENTRY_KEYWORDS = (
    "选品", "竞品", "同行", "市场", "数据", "生意", "参谋", "找货", "货源",
    "商机", "榜单", "排行", "热搜", "趋势", "分析", "洞察", "情报",
)

# 读全页链接：文字 + 地址。只读，不点。
LIST_ENTRIES_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const seen = new Set();
  const items = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const text = norm(a.textContent || a.getAttribute('title') || '');
    const href = String(a.getAttribute('href') || '');
    if (!text || text.length > 40) continue;
    const key = text + '|' + href;
    if (seen.has(key)) continue;
    seen.add(key);
    items.push({ text: text, href: href.slice(0, 240), target: a.getAttribute('target') || '' });
  }
  return { href: String(location.href || '').slice(0, 300), count: items.length, items: items };
})()
"""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="只读查找后台里的同行/竞品入口")
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--out", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    print("探针：在已登录的卖家后台里找「找同行 / 竞品」入口")
    print(f"  端口：{args.port}")
    print(f"  目标：{args.url}")
    print("  对平台：**只读** —— 打开这一页、读链接，**一个都不点**；不关任何标签页")
    if args.dry_run:
        print("\n--dry-run：什么都还没做。去掉这个参数才会真的连浏览器。")
        return 0

    try:
        cdp.browser_version(port=args.port)
    except Exception as error:  # noqa: BLE001
        print(f"\n连不上调试端口 {args.port}：{error}", file=sys.stderr)
        return 3

    target = find_or_open_tab(args.port, args.url)
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        print(f"拿到标签页但没有调试地址：{target}", file=sys.stderr)
        return 4
    session = cdp.CdpSession(ws_url, timeout=40.0)
    try:
        time.sleep(3.0)  # 后台首页是异步渲染的，等它一下再读
        try:
            state = guard_against_block(session, what="读卖家工作台首页")
        except RefusedByPlatform as refused:
            print(f"\n⛔ {refused}", file=sys.stderr)
            return 5
        print(f"\n落地：{state.get('href')}")
        print(f"标题：{state.get('title')}")
        print(f"节点数：{state.get('nodes')}")
        if state.get("suspicious_empty"):
            print("⚠️ 节点数偏低，页面可能是空壳 —— 下面的结果要打个问号再信")

        listing = session.evaluate(LIST_ENTRIES_JS)
    finally:
        session.close()

    items = listing.get("items") if isinstance(listing, dict) else None
    items = items or []
    print(f"\n页面上共读到 {len(items)} 条链接。")

    hits = [i for i in items if any(k in str(i.get("text") or "") for k in ENTRY_KEYWORDS)]
    print(f"\n=== 候选入口（命中 {len(hits)} 条）===")
    for item in hits:
        print(f"  · {item['text']}")
        print(f"      {item['href']}")
    if not hits:
        print("  （一条都没命中 —— 首页上没把这类入口露出来，可能需要进二级菜单，那要人点。）")

    others = [i for i in items if i not in hits][:40]
    print(f"\n=== 其余链接（前 {len(others)} 条，供人工翻看）===")
    for item in others:
        print(f"  · {item['text']}  →  {item['href'][:90]}")

    out = Path(args.out) if args.out else Path("backend/data/storage") / f"collector-probe-backend-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"page": state, "listing": listing}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n原始读数已写到 {out}")
    print("\n**下一步由人判断**：这些候选里哪些是真能用来找同行的？点进去之后是什么，我不替你试。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

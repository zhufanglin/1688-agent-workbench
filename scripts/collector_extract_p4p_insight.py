"""把 p4p 首页「商品洞察」模块**按 DOM 结构**逐字段读出来。

## 为什么要单独写这个

上一轮我是从 `innerText` 把整块文字拼出来切的，结果**数字粘连**：
「商品跃迁数40较行业均值↓ 297天」—— "297 天"很可能是排版粘连的产物。
拿这种字符串下判断，会得出**看起来很专业、实际上错**的结论。

正确做法：**只看每个元素的「直接文本节点」**，标签和数值就会自然分开，
再按结构配对（指标名 + 我们 + 同行 + 对比），而不是把一段话切一刀。

## 两种模式

    python scripts/collector_extract_p4p_insight.py --port 19222 --dump-tree   # 先看清结构
    python scripts/collector_extract_p4p_insight.py --port 19222 --extract     # 再按结构抽

**先跑 --dump-tree。** 结构没看清就写抽取规则，等于上一轮那个错的翻版。

## 它做什么、不做什么

**做**：打开 p4p 首页（或复用已有页），读「商品洞察」那一块的 DOM 结构与文本。**只读。**
**不做**：不点任何东西（不点导航、不点充值、不点"去加速/去投放"这类按钮）；不关标签页。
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
from app.services.collector.p4p_insight import (  # noqa: E402
    EXTRACT_JS,
    parse_insight,
    render,
)
from app.services.listing_browser import cdp  # noqa: E402

P4P_URL = "https://p4p.1688.com/main.html"

# 定位「商品洞察」模块：同时含"商品洞察"和"同行"的最小元素。
FIND_MODULE_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  let best = null, bestLen = Infinity;
  for (const el of document.querySelectorAll('*')) {
    const t = norm(el.textContent || '');
    if (t.includes('商品洞察') && t.includes('同行') && t.length < bestLen) {
      best = el; bestLen = t.length;
    }
  }
  if (!best) return {found: false};
  best.setAttribute('data-probe-module', '1');
  return {found: true, length: bestLen};
})()
"""

# 按深度遍历模块，**每行只记该元素的直接文本节点** —— 这正是把标签和数值分开的关键。
DUMP_TREE_JS = r"""
(() => {
  const root = document.querySelector('[data-probe-module="1"]');
  if (!root) return {found: false};
  const rows = [];
  let maxDepth = 0;
  const walk = (el, depth) => {
    if (depth > 16) return;
    if (depth > maxDepth) maxDepth = depth;
    const direct = Array.from(el.childNodes)
      .filter(n => n.nodeType === 3)
      .map(n => (n.textContent || '').replace(/\s+/g, ' ').trim())
      .filter(Boolean).join(' ');
    const kids = el.children ? el.children.length : 0;
    // 记下**有直接文本**的节点，以及**没有子元素**的叶子 —— 数值通常在叶子里。
    if (direct || kids === 0) {
      rows.push({
        d: depth,
        tag: el.tagName.toLowerCase(),
        cls: String(el.className || '').slice(0, 70),
        text: direct.slice(0, 70),
      });
    }
    for (const child of (el.children || [])) walk(child, depth + 1);
  };
  walk(root, 0);
  return {found: true, rows: rows.slice(0, 600), total: rows.length, maxDepth: maxDepth,
          allNodes: root.querySelectorAll('*').length};
})()
"""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="按 DOM 结构读 p4p 商品洞察（只读）")
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--url", default=P4P_URL)
    parser.add_argument("--wait", type=float, default=10.0)
    parser.add_argument("--dump-tree", action="store_true", help="打印模块的 DOM 结构")
    parser.add_argument("--extract", action="store_true", help="按结构抽成字段（默认）")
    parser.add_argument("--out", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    if not (args.dump_tree or args.extract):
        args.extract = True

    print("读 p4p 商品洞察（按 DOM 结构，不是切文字）")
    print(f"  端口：{args.port}    目标：{args.url}")
    print("  对平台：只读 —— 不点任何东西（不点充值、不点「去加速/去投放」）；不关标签页")
    if args.dry_run:
        print("\n--dry-run：什么都还没做。")
        return 0

    try:
        cdp.browser_version(port=args.port)
    except Exception as error:  # noqa: BLE001
        print(f"\n连不上调试端口 {args.port}：{error}", file=sys.stderr)
        return 3

    target = find_or_open_tab(args.port, args.url)
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        print(f"标签页没有调试地址：{target}", file=sys.stderr)
        return 4

    session = cdp.CdpSession(ws_url, timeout=40.0)
    try:
        time.sleep(args.wait)
        try:
            state = guard_against_block(session, what="p4p 首页")
        except RefusedByPlatform as refused:
            print(f"\n⛔ {str(refused)[:240]}", file=sys.stderr)
            return 5
        found = session.evaluate(FIND_MODULE_JS)
        if not found.get("found"):
            print("没找到「商品洞察」模块（可能页面还没渲染完，把 --wait 调大再试）",
                  file=sys.stderr)
            return 6
        print(f"\n模块定位成功，文本长度 {found.get('length')} 字。")
        if args.dump_tree:
            payload = session.evaluate(DUMP_TREE_JS)
        else:
            payload = session.evaluate(EXTRACT_JS)
    finally:
        session.close()

    if args.dump_tree:
        rows = payload.get("rows") or []
        print(f"结构行数：{payload.get('total')}（显示前 {len(rows)}）")
        print(f"模块内节点总数：{payload.get('allNodes')}    最深：{payload.get('maxDepth')} 层\n")
        print(f"{'深度':<4} {'标签':<12} {'直接文本':<44} class")
        print("-" * 118)
        for row in rows:
            print(f"{row['d']:<4} {row['tag']:<12} {row['text']:<44} {row['cls']}")
        out = Path(args.out) if args.out else Path("backend/data/storage") / f"p4p-insight-tree-{int(time.time())}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"page": state, "tree": payload}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"\n结构已写到 {out}")
        print("\n**下一步**：照着这份结构写按字段的抽取规则（指标名 / 我们 / 同行 / 对比），")
        print("不要回到「把整段文字切一刀」那种做法。")
        return 0

    snapshot = parse_insight(payload)
    print()
    print(render(snapshot))
    out = Path(args.out) if args.out else Path("backend/data/storage") / f"p4p-insight-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"page": state, "raw": payload, "parsed": snapshot.model_dump()},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始读数与解析结果已写到 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

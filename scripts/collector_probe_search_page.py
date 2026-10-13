"""把 1688 搜索页的结构读出来（**只读探针**），产出候选选择器。

## 为什么要有这个

`search_list.py` 里的 `SEARCH_BOX_FINDER` / `RESULT_CARD_SELECTOR` **不能靠猜**。
猜错了不是"点不到"，而是**可能点到别的东西** —— 比如某个提交按钮。而风控现场不可逆，
不像草稿写错了还能删。所以这两步必须先在真页面上读一次。

## 怎么用（两步，都是只读）

第一步，找搜索框（只看首页的输入框，不点任何东西）：

    python scripts/collector_probe_search_page.py --dry-run
    python scripts/collector_probe_search_page.py

第二步，找结果卡片（把第一步读到的搜索框选择器传进来）：

    python scripts/collector_probe_search_page.py --keyword 食品类包装盒 --box 'input#home-search' --dry-run
    python scripts/collector_probe_search_page.py --keyword 食品类包装盒 --box 'input#home-search'

第二步会**在搜索框里输入关键词并回车** —— 这是"人也会走的路径"。
它不点商品、不翻页、不改任何数据；回车之后只读一次结果页的 DOM 结构。

## 它不做什么

* **不关任何标签页。** 探针可能新开一个页，那个页留在那儿 ——
  "执行器永不关标签页"是本仓库的既有约定（关掉的就是人接管的现场）。
* 不点击商品、不翻页、不滚到底（滚动也是动作，留给真采集）。
* 不写平台的任何数据。整个脚本对平台是只读的。

## 键盘输入为什么不用鼠标事件

`Input.dispatchMouseEvent` 在这个项目里**静默不生效**（点不动也不报错），
所以输入走 `CdpSession.type_text`（它内部用的是 `Input.dispatchKeyEvent`）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.collector.search_list import PROBE_JS, SEARCH_HOME_URL  # noqa: E402
from app.services.listing_browser import cdp  # noqa: E402

# 在结果页上找"商品卡片容器"的启发式：一个容器里挂着多少个指向商品的链接。
# 取重复次数够多、层级最深的那些 —— 列表项的父节点通常就长这样。
PROBE_RESULTS_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const byHref = (root) => root.querySelectorAll('a[href*="/offer/"], a[href*="detail.1688.com"]').length;
  const total = byHref(document);
  const candidates = [];
  for (const el of document.querySelectorAll('div, li, ul')) {
    const n = byHref(el);
    if (n < 3) continue;
    const childCount = el.children.length || 1;
    candidates.push({
      tag: el.tagName.toLowerCase(),
      cls: norm(String(el.className || '')).slice(0, 160),
      id: el.id || '',
      offers: n,
      children: childCount,
      avg: Math.round((n / childCount) * 100) / 100,
      depth: (() => { let d = 0, p = el; while (p && p.parentElement) { d++; p = p.parentElement; } return d; })(),
    });
  }
  candidates.sort((a, b) => (b.depth - a.depth) || (b.offers - a.offers));
  return {
    href: String(location.href || '').slice(0, 300),
    title: String(document.title || '').slice(0, 120),
    offer_links: total,
    candidates: candidates.slice(0, 15),
  };
})()
"""


def _endpoint(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def pick_or_open(port: int, url: str) -> dict:
    """只有**已经有一个页正好停在目标地址上**时才复用它；否则新开一个。

    为什么不"复用任意一个 1688 页"：那会读到**错的那一页** ——
    比如复用到一个商品详情页，却在里面找首页的搜索框，读出来的候选全是错的，
    而且看起来像"平台改版了"。这种错极难查，因为它不报错。

    为什么不复用之后就导航过去：导航会把那个页从原来的位置带走，
    而它可能是人正在看的现场。**可以新开页，不可以动已有的页。**
    """
    for target in cdp.list_targets(port=port):
        if target.get("type") != "page":
            continue
        current = str(target.get("url") or "")
        if current == url or current.rstrip("/") == url.rstrip("/"):
            return target
    return cdp.open_tab(port=port, url=url)


def probe(port: int, url: str, expression: str) -> dict:
    target = pick_or_open(port, url)
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        raise SystemExit(f"拿到标签页但没有调试地址：{target}")
    session = cdp.CdpSession(ws_url, timeout=30.0)
    try:
        return session.evaluate(expression)
    finally:
        session.close()


def press_enter(session) -> None:
    """回车。`type_text` 走的是 `Input.insertText`（只插文字、不带按键），所以单独敲一次。

    用键盘事件而不是"找搜索按钮点一下"：键盘在这个项目里是可靠的，
    而鼠标事件（`Input.dispatchMouseEvent`）会**静默不生效**。
    """
    for kind in ("rawKeyDown", "keyUp"):
        params = {
            "type": kind, "key": "Enter", "code": "Enter",
            "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
        }
        if kind == "rawKeyDown":
            params["text"] = "\r"
        session.send("Input.dispatchKeyEvent", params)


def type_and_search(port: int, box_selector: str, keyword: str) -> None:
    """在搜索框里输入关键词并回车。**这是人也会走的路径** —— 不拼 URL 直开。"""
    target = pick_or_open(port, SEARCH_HOME_URL)
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        raise SystemExit(f"拿到标签页但没有调试地址：{target}")
    session = cdp.CdpSession(ws_url, timeout=30.0)
    try:
        center = cdp.element_center(session, box_selector)
        session.click(center["x"], center["y"])
        session.type_text(keyword, clear=True)
        # 判据是"输入框到底拿到焦点没有"，不是"我点过了" —— 鼠标事件可能静默无效。
        focused = session.evaluate(
            "(() => { const el = document.activeElement;"
            " return el ? [el.tagName, el.name || '', el.id || ''].join('|') : ''; })()"
        )
        print(f"  输入框焦点：{focused!r}")
        if not focused:
            raise SystemExit(
                "点完之后没有任何元素处于焦点 —— 键盘事件多半没落到搜索框上。"
                "别硬来：把 --box 换成更准的选择器再试。"
            )
        press_enter(session)
    finally:
        session.close()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="读 1688 搜索页结构（只读探针）")
    parser.add_argument("--port", type=int, default=9222, help="Chrome 调试端口（默认 9222）")
    parser.add_argument("--url", default=SEARCH_HOME_URL, help="第一步打开的页面")
    parser.add_argument("--keyword", default="", help="给了就进第二步：搜这个关键词再看结果页")
    parser.add_argument("--box", default="", help="第二步用的搜索框选择器（第一步读出来的）")
    parser.add_argument("--out", default="", help="把结果 JSON 写到哪（默认写进 storage/）")
    parser.add_argument("--dry-run", action="store_true", help="只说打算做什么，不连浏览器")
    args = parser.parse_args(argv[1:])

    if args.keyword and not args.box:
        print("第二步需要 --box（搜索框选择器）。先跑不带 --keyword 的第一步把它读出来。",
              file=sys.stderr)
        return 2

    step = "结果页" if args.keyword else "首页"
    print(f"探针（第{'二' if args.keyword else '一'}步：找{'结果卡片' if args.keyword else '搜索框'}）")
    print(f"  端口：{args.port}")
    print(f"  目标：{args.url if not args.keyword else f'在 {args.box} 输入「{args.keyword}」并回车'}")
    print("  对平台：只读（不点商品、不翻页、不改数据）；**不关任何标签页**")

    if args.dry_run:
        print("\n--dry-run：什么都还没做。去掉这个参数才会真的连浏览器。")
        return 0

    try:
        cdp.browser_version(port=args.port)
    except Exception as error:  # noqa: BLE001
        print(f"\n连不上 {_endpoint(args.port)} 的 Chrome：{error}", file=sys.stderr)
        print("  服务器上要先起 1688-chrome（systemd），或把 SSH 隧道 19222→9222 拉起来。",
              file=sys.stderr)
        return 3

    if args.keyword:
        type_and_search(args.port, args.box, args.keyword)
        time.sleep(2.0)
        payload = probe(args.port, args.url, PROBE_RESULTS_JS)
        print(f"\n结果页：{payload.get('href')}")
        print(f"  商品链接总数：{payload.get('offer_links')}")
        print("  候选卡片容器（按层级由深到浅）：")
        for item in payload.get("candidates", []):
            print(f"    - {item['tag']}.{item['cls'][:70] or '(无 class)'}"
                  f"  offers={item['offers']} children={item['children']} avg={item['avg']}")
        print("\n把最像「一条商品」的那个容器的选择器填进 search_list.py 的 RESULT_CARD_SELECTOR。")
    else:
        payload = probe(args.port, args.url, PROBE_JS)
        print(f"\n首页：{payload.get('href')}  （{payload.get('title')}）")
        print(f"  节点总数：{payload.get('shadows')}")
        print("  输入框候选：")
        for item in payload.get("inputs", []):
            label = f"{item['tag'].lower()}"
            if item.get("id"):
                label += f"#{item['id']}"
            if item.get("name"):
                label += f"[name=\"{item['name']}\"]"
            print(f"    - {label}  type={item.get('type')}  placeholder={item.get('placeholder')!r}")
        print("\n把最像「搜索框」的那个选择器填进 search_list.py 的 SEARCH_BOX_FINDER，"
              "然后用 --keyword + --box 跑第二步。")

    out = Path(args.out) if args.out else Path("storage") / f"collector-probe-{step}-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始读数已写到 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

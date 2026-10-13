"""找「**具体竞品明细**」的入口，并验证它到底能不能取到数。

## 为什么要有这个

到目前为止 L2（同行/竞品）只找到**聚合均值**（p4p 首页「商品洞察」里的同行均值），
它回答「同行平均什么样」，**回答不了「谁在跟我抢这个词」** —— 而后者才是原方案里
「前排画像」要的东西。

已排除的路：
  * `www.1688.com` 搜前台 —— 整页 deny（`cloud_ip_bl` 云 IP 黑名单）
  * `sycm.1688.com` 竞品接口 —— 返回 HTML 而非 JSON（被风控接管）

还没走过的路：**后台的二级菜单**。生意参谋的「竞争」栏目下有
竞店监控 / 竞店识别 / 竞店分析 / 竞品监控 / 竞品识别 / 竞品分析 / 竞争群体 / 竞店竞品配置，
它们可能要求"先配置竞店才有明细" —— 那就要先知道这些页到底存不存在、路由是什么。

## 两个子命令

    # 1) 扫导航：把页面上出现的候选路由全读出来（**一个都不点**）
    python scripts/collector_probe_competitor_pages.py --port 19222 --scan-nav https://sycm.1688.com/

    # 2) 验可达：抓这一页的接口，判断是真 JSON 数据还是被 HTML 接管
    python scripts/collector_probe_competitor_pages.py --port 19222 --check https://sycm.1688.com/ms/compete/shopMonitor

## ★ 判据（这是这个脚本存在的核心）

**不看 DOM 长什么样，看接口返回什么。**

教训（2026-09-16，同一天内踩的第二次）：曾经用「DOM 里有没有表格和数字」判断页面能不能取数，
得出「13 个页只有壳」，**结论是错的** —— 那些页的接口返回的是完整真数据，只是没渲染进 DOM。
更坑的是：1688 的接口**不设 content-type**，`.json` 接口的 `mimeType` 报的就是 `text/html`，
所以"mime 是 html 就算可疑"这条规则**在这里整条失效**。

所以这里的判据是**看响应体本身**：
  * 体以 `<` 开头（`<!DOCTYPE` / `<html`）→ **HTML 接管** = 被风控拦，取不到数
  * 体以 `{` / `[` 开头 → **真 JSON**，再看里面有没有实质数据（数字、数组、data 字段）
  * 两者都不是 → 记 UNKNOWN，不猜

## 它做什么、不做什么

**做**：打开/复用标签页 → 开 Network 域 → 加载一次 → 收集接口响应与响应体 → 出结论。

**不做**：**不点任何东西**（不点菜单、不点"订购"、不点配置）。不发出页面加载之外的额外请求。
不关任何标签页。
"""
from __future__ import annotations

import argparse
import json
import re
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

# 挑"可能是竞品明细"的路由用。宁可多挑几条给人看，也不自己判定"这个肯定不是"。
NAV_KEYWORDS = (
    "竞品", "竞店", "竞争", "对手", "同行", "对比", "明细", "监控", "识别",
    "分析", "洞察", "情报", "排行", "榜单", "市场",
)

# 静态资源不算接口。
_STATIC_EXT = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg",
               ".woff", ".woff2", ".ttf", ".ico", ".webp", ".mp4")

# ---------------------------------------------------------------- JS: 扫导航

SCAN_NAV_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const out = [];
  const seen = new Set();
  const push = (kind, text, value) => {
    if (!value) return;
    const key = kind + '|' + value;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ kind: kind, text: text.slice(0, 40), value: String(value).slice(0, 300) });
  };

  // 1) 普通链接
  for (const a of document.querySelectorAll('a[href]')) {
    push('a', norm(a.textContent || a.getAttribute('title') || ''), a.getAttribute('href'));
  }
  // 2) SPA 路由属性（p4p 用 krumppageid / pageId）
  for (const el of document.querySelectorAll('*')) {
    for (const attr of Array.from(el.attributes || [])) {
      const name = String(attr.name || '');
      const value = String(attr.value || '');
      if (!/^(data-|krump)/i.test(name)) continue;
      if (!/pageid|route|path|url|href|menu/i.test(name)) continue;
      push('attr:' + name, norm(el.textContent || ''), value);
    }
  }
  // 3) 内联脚本里的路由字面量（/ms/xxx 这种）
  const routes = new Set();
  for (const s of document.querySelectorAll('script')) {
    const body = String(s.textContent || '');
    if (!body || body.length > 400000) continue;
    for (const m of body.matchAll(/["'\`](\/[a-zA-Z0-9_\-\/]{4,80})["'\`]/g)) {
      if (/^\/ms\/|^\/work\/|^\/app\//.test(m[1])) routes.add(m[1]);
    }
  }
  for (const r of routes) push('route', '', r);

  return {
    href: String(location.href || '').slice(0, 300),
    title: document.title,
    nodes: document.querySelectorAll('*').length,
    items: out.slice(0, 1200),
  };
})()
"""

# ------------------------------------------------------- JS: 读接口里的实质数据

# 取响应体前若干字符做判断。**不解析整包** —— 只为了分清 HTML / JSON。
BODY_HEAD = 1200


def looks_like_api(url: str) -> bool:
    lowered = url.lower().split("?")[0]
    if any(lowered.endswith(ext) for ext in _STATIC_EXT):
        return False
    host_and_path = lowered
    return any(hint in host_and_path for hint in
               ("/api", "/ms/", "/work/", ".json", "mtop", "/h5/", "/data/", "query", "list", "report", "get"))


def classify_body(body: str) -> tuple[str, str]:
    """返回 (kind, 说明)。kind ∈ html / json / empty / unknown。

    **这是本脚本的核心判据** —— 只看响应体开头，不靠 mime
    （1688 的接口 mime 一律报 text/html，靠它判会全错）。
    """
    head = (body or "").lstrip()
    if not head:
        return "empty", "空响应体"
    lowered = head[:200].lower()
    if lowered.startswith("<!doctype") or lowered.startswith("<html") or lowered.startswith("<"):
        if "punish" in head[:BODY_HEAD] or "Access denied" in head[:BODY_HEAD] or "captcha" in head[:BODY_HEAD].lower():
            return "html", "HTML 拦截页（风控接管）"
        return "html", "HTML（不是 JSON —— 接口被接管）"
    if head[0] in "{[":
        return "json", "JSON"
    return "unknown", f"无法判定，开头是：{head[:60]!r}"


def json_has_data(body: str) -> tuple[bool, str]:
    """粗判这份 JSON 里有没有**实质数据**，还是只是个成功空壳。"""
    try:
        payload = json.loads(body)
    except Exception as error:  # noqa: BLE001
        return False, f"JSON 解析失败：{type(error).__name__}"
    if isinstance(payload, list):
        return (len(payload) > 0), f"顶层数组，{len(payload)} 项"
    if not isinstance(payload, dict):
        return False, f"顶层是 {type(payload).__name__}"

    notes: list[str] = []
    has = False
    for key in ("data", "result", "content", "list", "items", "rows", "records", "model"):
        value = payload.get(key)
        if value is None:
            continue
        if isinstance(value, list):
            notes.append(f"{key}=数组{len(value)}项")
            has = has or len(value) > 0
        elif isinstance(value, dict):
            keys = [k for k in value.keys()]
            notes.append(f"{key}=对象{len(keys)}键")
            has = has or len(keys) > 0
        else:
            notes.append(f"{key}={str(value)[:30]}")
            has = True
    for key in ("success", "ok", "code", "ret", "status"):
        if key in payload:
            notes.append(f"{key}={str(payload.get(key))[:20]}")
    return has, "；".join(notes) or "顶层没有常见的数据字段"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="找并验证「具体竞品明细」入口（只读，不点任何东西）")
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--scan-nav", default="", help="扫这一页的导航/路由，不点任何东西")
    parser.add_argument("--check", default="", help="抓这一页的接口，判断能不能取数")
    parser.add_argument("--wait", type=float, default=15.0, help="加载后等多久")
    parser.add_argument("--save-bodies", action="store_true",
                        help="把接口响应体原文一起存下来（判断「它到底返回了什么」只能靠原文）")
    parser.add_argument("--body-chars", type=int, default=6000)
    parser.add_argument("--out", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    if not (args.scan_nav or args.check):
        parser.error("要么 --scan-nav，要么 --check")

    mode = "scan-nav" if args.scan_nav else "check"
    target_url = args.scan_nav or args.check

    print(f"探针：{mode}")
    print(f"  端口：{args.port}")
    print(f"  目标：{target_url}")
    print("  对平台：**只读** —— 不点任何东西；不发出页面加载之外的额外请求；不关标签页")
    if args.dry_run:
        print("\n--dry-run：什么都还没做。去掉这个参数才会真的连浏览器。")
        return 0

    try:
        cdp.browser_version(port=args.port)
    except Exception as error:  # noqa: BLE001
        print(f"\n连不上调试端口 {args.port}：{error}", file=sys.stderr)
        return 3

    target = find_or_open_tab(args.port, target_url)
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        print(f"拿到标签页但没有调试地址：{target}", file=sys.stderr)
        return 4

    responses: dict[str, dict] = {}
    bodies: dict[str, str] = {}

    def sink(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method != "Network.responseReceived":
            return
        response = params.get("response") or {}
        url = str(response.get("url") or "")
        if not looks_like_api(url):
            return
        responses[params.get("requestId") or url] = {
            "url": url,
            "status": response.get("status"),
            "mime": response.get("mimeType"),
        }

    session = cdp.CdpSession(ws_url, timeout=60.0)
    session.on_event(sink)
    result: dict = {}
    try:
        if mode == "check":
            session.send("Network.enable", {"maxResourceBufferSize": 20 * 1024 * 1024})
            session.send("Page.enable")
            print("  重新加载页面…")
            session.send("Page.reload", {"ignoreCache": True})

        time.sleep(args.wait)

        try:
            state = guard_against_block(session, what=f"{mode} 时的页面")
            print(f"  落地：{state.get('href')}  节点：{state.get('nodes')}")
            if state.get("suspicious_empty"):
                print("  ⚠️ 节点数偏低 —— 页面可能是空壳")
        except RefusedByPlatform as refused:
            print(f"  ⛔ {str(refused)[:240]}")
            state = {"href": target_url, "refused": True}

        if mode == "scan-nav":
            result = {"nav": session.evaluate(SCAN_NAV_JS)}
        else:
            # 取每一条接口的响应体自己看 —— **不靠 mime 判**（1688 的接口 mime 全是 text/html）
            for rid, meta in list(responses.items()):
                try:
                    body = session.send("Network.getResponseBody", {"requestId": rid})
                    bodies[rid] = str(body.get("body") or "")[:BODY_HEAD * 6]
                except Exception as error:  # noqa: BLE001
                    meta["body_error"] = f"{type(error).__name__}: {str(error)[:100]}"
            for rid, meta in responses.items():
                body = bodies.get(rid, "")
                kind, note = classify_body(body)
                meta["body_kind"] = kind
                meta["body_note"] = note
                if kind == "json":
                    has_data, detail = json_has_data(body)
                    meta["has_data"] = has_data
                    meta["data_note"] = detail
                # 留一份响应体原文 —— 「这个接口到底返回了什么」只有原文能回答，
                # 靠摘要字段判断会漏掉不常见的结构（这个仓库栽过：判据截断比没有判据更坏）。
                if args.save_bodies and body:
                    meta["body"] = body[: args.body_chars]
            result = {"page": state, "apis": list(responses.values())}
    finally:
        session.close()

    # --------------------------------------------------------------- 输出
    if mode == "scan-nav":
        nav = result.get("nav") or {}
        items = nav.get("items") or []
        print(f"\n共读到 {len(items)} 条候选路由/属性。")
        hits = [i for i in items
                if any(k in str(i.get("text") or "") or k in str(i.get("value") or "")
                       for k in NAV_KEYWORDS)]
        print(f"\n=== 命中竞品/竞争类关键词的（{len(hits)} 条）===")
        for item in hits[:80]:
            print(f"  [{item['kind']:<18}] {item['text']:<26} {item['value']}")
        print(f"\n=== 其余前 60 条（供人工翻看）===")
        others = [i for i in items if i not in hits][:60]
        for item in others:
            print(f"  [{item['kind']:<18}] {item['text']:<26} {item['value']}")
    else:
        apis = result.get("apis") or []
        json_with_data = [a for a in apis if a.get("body_kind") == "json" and a.get("has_data")]
        html_taken = [a for a in apis if a.get("body_kind") == "html"]
        json_empty = [a for a in apis if a.get("body_kind") == "json" and not a.get("has_data")]

        print(f"\n共 {len(apis)} 条接口；"
              f"真 JSON 且有数据 {len(json_with_data)} / JSON 但空 {len(json_empty)} / "
              f"HTML 接管 {len(html_taken)}")

        if json_with_data:
            print("\n=== ✅ 真数据（这些是能用的）===")
            for api in json_with_data[:25]:
                print(f"  · {api['url'][:130]}")
                print(f"      {api.get('data_note')}")
        if html_taken:
            print("\n=== ⛔ HTML 接管（被风控拦，取不到数）===")
            for api in html_taken[:10]:
                print(f"  · {api['url'][:130]}")
                print(f"      {api.get('body_note')}")
        if json_empty:
            print("\n=== ⚠️ JSON 但没数据（可能是空壳/未订阅/无权限）===")
            for api in json_empty[:15]:
                print(f"  · {api['url'][:130]}")
                print(f"      {api.get('data_note')}")

    out = Path(args.out) if args.out else (
        Path("backend/data/storage") / f"competitor-probe-{mode}-{int(time.time())}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始读数已写到 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

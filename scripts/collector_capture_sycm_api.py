"""抓生意参谋页面的接口返回，判断"响应格式错误或 code 不为 0"的根因。

## 为什么要有这个

`sycm.1688.com` 的导航渲染正常（节点数 400+），但**数据区是空的**，页面只留一句
`响应格式错误或 code 不为 0`。连**订购页**都这样 —— 而订购页必须对非订阅用户正常渲染，
所以"未订阅"解释不了它。

两种可能处理方式完全不同：
  (a) 未订阅 —— 花钱能解决
  (b) 接口拿不到数据 —— **花钱解决不了**，得换路子

订阅是不可退的支出，所以在花钱之前必须先分开这两件事。**这个脚本就是干这个的。**

## 核心假设（也是要验证的东西）

前端期望 JSON、拿到的却是别的东西（HTML 错误页 / 登录跳转 / 空响应），
于是抛出"响应格式错误"。
所以脚本**重点标出两类**：HTTP 状态不是 200 的，以及 **URL 像接口、mime 却是 html** 的。

## 用法

    python scripts/collector_capture_sycm_api.py --port 19222 --dry-run
    python scripts/collector_capture_sycm_api.py --port 19222
    python scripts/collector_capture_sycm_api.py --port 19222 --url https://sycm.1688.com/ms/compete/shopMonitor

## 它做什么、不做什么

**做**：打开目标页 → 开 Network 域 → 重新加载一次 → 收集响应（含响应体头部）→ 出报告。

**不做**：不点页面上的任何东西（不点订购、不点菜单）。**只加载 + 观察。**
不关标签页。发出的请求就是**这次页面加载本来就会发的那些**，没有额外制造流量。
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

DEFAULT_URL = "https://sycm.1688.com/ms/personal/version"

# 像接口的地址：这些才是"响应格式错误"的来源。静态资源不用管。
API_HINTS = ("/api/", "/ms/", ".json", "mtop", "query", "get", "list", "report")

BODY_HEAD = 400


def looks_like_api(url: str) -> bool:
    lowered = url.lower()
    if any(lowered.endswith(ext) for ext in (".js", ".css", ".png", ".jpg", ".gif", ".svg", ".woff", ".woff2", ".ico")):
        return False
    return any(hint in lowered for hint in API_HINTS)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="抓生意参谋接口返回（只读，不点任何东西）")
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--wait", type=float, default=15.0, help="加载后等多久再收工")
    parser.add_argument("--out", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    print("抓包：生意参谋接口返回")
    print(f"  端口：{args.port}")
    print(f"  目标：{args.url}")
    print(f"  等 {args.wait} 秒收工")
    print("  对平台：**只读** —— 只加载一次页面并观察它自己发出的请求；**不点任何东西**；不关标签页")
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

    responses: dict[str, dict] = {}
    failures: list[dict] = []

    def sink(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Network.responseReceived":
            response = params.get("response") or {}
            url = str(response.get("url") or "")
            if not looks_like_api(url):
                return
            responses[params.get("requestId") or url] = {
                "url": url,
                "status": response.get("status"),
                "mime": response.get("mimeType"),
                "type": params.get("type"),
            }
        elif method == "Network.loadingFailed":
            failures.append({
                "requestId": params.get("requestId"),
                "error": params.get("errorText"),
                "blocked": params.get("blockedReason"),
            })

    session = cdp.CdpSession(ws_url, timeout=60.0)
    session.on_event(sink)
    try:
        session.send("Network.enable", {"maxResourceBufferSize": 20 * 1024 * 1024})
        session.send("Page.enable")
        print("  重新加载页面…")
        session.send("Page.reload", {"ignoreCache": True})
        time.sleep(args.wait)

        try:
            state = guard_against_block(session, what="抓包时的页面")
            print(f"  落地：{state.get('href')}  节点：{state.get('nodes')}")
        except RefusedByPlatform as refused:
            print(f"  ⛔ {str(refused)[:240]}")

        # 取响应体：只取可能出问题的那一类，别把 200 的正常接口全拉一遍
        suspicious = [
            (rid, meta) for rid, meta in responses.items()
            if meta.get("status") != 200
            or "html" in str(meta.get("mime") or "").lower()
            or "text/plain" in str(meta.get("mime") or "").lower()
        ]
        for rid, meta in suspicious:
            try:
                body = session.send("Network.getResponseBody", {"requestId": rid})
                meta["body_head"] = str(body.get("body") or "")[:BODY_HEAD]
                meta["body_base64"] = bool(body.get("base64Encoded"))
            except Exception as error:  # noqa: BLE001
                meta["body_error"] = f"{type(error).__name__}: {str(error)[:120]}"
    finally:
        session.close()

    total = len(responses)
    print(f"\n共记录到 {total} 条像接口的响应，其中 {len(suspicious)} 条可疑"
          f"（非 200 / 返回 HTML / text-plain）。")

    if suspicious:
        print("\n=== 可疑响应（这些就是「响应格式错误」的候选来源）===")
        for _rid, meta in suspicious:
            print(f"\n  URL   : {meta['url'][:150]}")
            print(f"  状态  : {meta['status']}   mime: {meta['mime']}")
            head = (meta.get("body_head") or "").replace("\n", " ")[:280]
            print(f"  返回体: {head or meta.get('body_error')}")
    else:
        print("\n没有可疑响应 —— 说明接口都正常返回了 JSON。")
        print("那「响应格式错误」的原因在别处（前端解析 / 需要额外参数 / 收工太早）。")
        print("可以把 --wait 调大再跑一次，看是不是加载慢。")

    print(f"\n=== 失败的请求（{len(failures)} 条）===")
    for item in failures[:10]:
        print(f"  - {item.get('error')}  blocked={item.get('blocked')}")

    out = Path(args.out) if args.out else Path("backend/data/storage") / f"sycm-api-capture-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"page": args.url, "responses": list(responses.values()),
                               "failures": failures}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n原始记录已写到 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

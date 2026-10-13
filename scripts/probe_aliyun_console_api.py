"""抓出阿里云 ECS 控制台真正调用的后端接口（只读）。

第一版用页面里的 fetch/XHR 钩子，被 `Page.reload` 连锅端了（reload 会重建 JS 上下文，
钩子随之消失，于是抓到 0 条）。改用 CDP 的 `Network` 域 —— 它在浏览器进程里，
不受页面 reload 影响，这是"看清接口长什么样"的正确工具。

顺带确认一个反例：`https://ecs.console.aliyun.com/api/DescribeInstances` 返回的是
365KB 的 HTML 外壳（SPA 的 catch-all），**不是网关** —— 所以别照着 `/api/<Action>` 猜。

用法：
    python scripts/probe_aliyun_console_api.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

URL = ("https://ecs.console.aliyun.com/server/i-7xvgduhoh1tminoks0zt/detail"
       "?regionId=cn-guangzhou")

# 2026-09-15 实测结果：控制台的业务接口走
#     https://fecs.console.aliyun.com/data/api.json
# （`https://ecs.console.aliyun.com/api/<Action>` 返回的是 356KB 的 SPA 外壳，是条死路，
#   别再照着 `/api/<Action>` 猜）。所以只盯这一个网关，顺便把它的调用格式抄下来。
WANT = ("data/api.json",)


def close_only(port: int, target_id: str) -> None:
    """只关指定的那一个页。别的作业可能正用着它们，别按 URL 批量关。"""
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json/close/{target_id}", timeout=8):
            pass
    except Exception:  # noqa: BLE001
        pass
    time.sleep(1.0)


def main() -> int:
    port = 9222
    before = {i["id"] for i in cdp.list_targets(port) if i.get("type") == "page"}
    print(f"打开前有 {len(before)} 个标签页")

    target = cdp.open_tab(port, URL)
    mine = target["id"]
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=25.0)
    session.auto_accept_dialogs()

    captured: list[dict] = []

    def sink(msg: dict) -> None:
        method = msg.get("method")
        if method == "Network.requestWillBeSent":
            req = msg["params"]["request"]
            url = req["url"]
            if any(k in url for k in WANT):
                captured.append({
                    "m": req["method"], "url": url.split("?")[0],
                    "query": url.split("?", 1)[1] if "?" in url else "",
                    "post": req.get("postData") or "",
                })
        elif method == "Network.responseReceived":
            resp = msg["params"]["response"]
            if any(k in resp["url"] for k in WANT):
                captured.append({"m": "RESP", "url": resp["url"].split("?")[0],
                                 "status": resp["status"]})

    session.on_event(sink)

    try:
        session.send("Network.enable", {"maxPostDataSize": 512 * 1024})
        for _ in range(40):
            if session.evaluate("document.readyState === 'complete'"):
                break
            time.sleep(1)
        time.sleep(8)

        print("reload 一次，把接口都调出来…")
        session.send("Page.reload", {"ignoreCache": False})
        time.sleep(4)
        for _ in range(40):
            try:
                if session.evaluate("document.readyState === 'complete'"):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1)
        time.sleep(15)

        print(f"\n抓到 {len(captured)} 条候选请求，去重后：")
        seen: set[str] = set()
        lines: list[str] = []
        for item in captured:
            if item["m"] == "RESP":
                continue
            key = f'{item["m"]} {item["url"]}'
            if key in seen:
                continue
            seen.add(key)
            lines.append(f'  {key}')
            if item["query"]:
                lines.append(f'      query: {item["query"][:600]}')
            if item["post"]:
                lines.append(f'      post : {item["post"][:600]}')

        # 一并落盘：调用格式要照着抄，别只在屏幕上过一次。
        out = ROOT / "artifacts" / "aliyun-console-api.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(captured, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        lines.append(f"\n完整抓包已落盘：{out}")
        block = "\n".join(lines)
        print(block)
        (ROOT / "artifacts" / "aliyun-console-api.txt").write_text(
            block, encoding="utf-8")

        print("\n响应码（只列 api.json）：")
        for item in captured:
            if item["m"] == "RESP":
                print(f'  [{item["status"]}] {item["url"]}')
    finally:
        session.on_event(None)
        session.close()
        close_only(port, mine)

    after = {i["id"] for i in cdp.list_targets(port) if i.get("type") == "page"}
    print(f"\n关闭后剩 {len(after)} 个标签页；我这次泄漏的页：{len(after - before)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

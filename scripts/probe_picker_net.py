"""诊断：主图弹层为什么"推了文件却没人处理"。

只测量、不下结论。抓五路证据：
  ① 弹层帧里到底有几个 file input（驱动推的是 `.uploader input[type=file]`，回退到任意 input）
  ② 就绪判据的几个事实：`.uploader select` 在不在、计数文案在不在
  ③ **弹层内所有接口的返回**（含响应体）—— 找 4xx/5xx 或"空间已满/未登录"这类明确话术
  ④ **弹层内的 JS 异常与 console.error** —— 应用自己报的错，前面的探针一律看不见
  ⑤ 推入文件后 25 秒内平台自有计数的变化

图片路径**全部从磁盘/规格文件读**，脚本里不写中文路径常量
（写 heredoc 里会经 SSH 编码坏掉，glob 变空，"推了 0 个文件"）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.folder_intake import build_plan                      # noqa: E402
from app.services.listing_browser import cdp, drivers                  # noqa: E402

WATCH = ("material", "space", "album", "upload", "picman", "image")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--prefix", default="13-")
    parser.add_argument("--observe", type=float, default=25.0)
    args = parser.parse_args()

    root = next(p for p in Path("/opt").iterdir() if p.name.startswith("20260723"))
    spec = json.loads(
        Path("/opt/1688-agent/scripts/batch-specs/20260916.json").read_text(encoding="utf-8"))
    item = next(i for i in spec["items"] if i["name"].startswith(args.prefix))
    plan = build_plan(root)
    cand = next(c for c in plan.candidates if c.key == item["candidate"])
    group = cand.main_sets[int(item["main_set_index"])]
    paths = [root / im.relative_path for im in group.images]
    print(f"  候选 {cand.display_name} / 套 {group.folder}")
    print(f"  图片 {len(paths)} 张，全部存在：{all(p.exists() for p in paths)}")
    if not all(p.exists() for p in paths):
        print("  不存在的:", [str(p) for p in paths if not p.exists()])
        return 1

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    for p in pages:
        print(f"  可用页: {(p.get('url') or '')[:95]}")
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页（先跑一次批量，让执行器把页面留下）")
        return 1

    sub_targets = [t for t in cdp.list_targets(args.port)
                   if t.get("type") in ("iframe", "other") and "picman" in (t.get("url") or "")]
    print(f"  OOPIF 形式的 picman 子目标: {len(sub_targets)} 个（有的话网络事件不在本会话里）")

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)

    traffic: list[tuple[str, str, str]] = []
    bodies_seen: list[tuple[str, str]] = []          # (requestId, url)
    json_ids: list[str] = []

    def sink(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Runtime.exceptionThrown":
            detail = params.get("exceptionDetails") or {}
            desc = str((detail.get("exception") or {}).get("description") or "")
            traffic.append(("JS异常", str(detail.get("text"))[:60], desc[:220]))
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") in ("error", "warning"):
                parts = [str(a.get("value") or a.get("description") or "")
                         for a in (params.get("args") or [])]
                traffic.append((f"console.{params['type']}", "", " ".join(parts)[:220]))
        elif method == "Network.requestWillBeSent":
            url = params["request"].get("url", "")
            bodies_seen.append((params["requestId"], url))
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            url = resp.get("url", "")
            status = resp.get("status") or 0
            if "json" in (resp.get("mimeType") or ""):
                json_ids.append(params["requestId"])
            if status >= 400 or any(k in url.lower() for k in WATCH):
                traffic.append((f"HTTP{status}", "", url[:160]))
        elif method == "Network.loadingFailed":
            url = next((u for rid, u in bodies_seen if rid == params.get("requestId")), "")
            traffic.append(("加载失败", (params.get("errorText") or "")[:40], url[:160]))

    session.on_event(sink)
    try:
        session.send("Network.enable", {"maxTotalBufferSize": 40_000_000}, timeout=10)
        session.send("Runtime.enable", timeout=10)
        session.send("Log.enable", timeout=10)

        # 从干净状态开始：先收起可能残留的弹层
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)
        traffic.clear()

        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        print(f"  「添加图片」位置 {box}")
        session.click(box["x"], box["y"])
        time.sleep(7)

        frame_id = session.wait_for_frame("picman.1688.com", timeout=25)
        if not frame_id:
            print("  ❌ picman 帧没出现")
            return 1
        ctx = session.isolated_context(frame_id, name="netprobe")
        time.sleep(3)

        facts = json.loads(session.evaluate(r"""
        (() => {
          const inputs = [...document.querySelectorAll('input[type=file]')].map((el, i) => ({
            i, cls: (el.className || '').slice(0, 44),
            multiple: !!el.multiple, accept: (el.accept || '').slice(0, 24),
            files: el.files ? el.files.length : -1,
          }));
          const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
          const counter = txt.match(/要插入的图片\s*[（(]\s*(\d+)\s*\/\s*(\d+)\s*[）)]/);
          return JSON.stringify({
            ready: document.readyState,
            uploaderSelect: !!document.querySelector('.uploader select'),
            uploaderInputs: [...document.querySelectorAll('.uploader input[type=file]')].length,
            inputs,
            counterText: counter ? counter[0] : null,
            hasUploader: !!document.querySelector('.uploader'),
            bodyHead: txt.slice(0, 260),
          });
        })()
        """, context_id=ctx))
        for key in ("ready", "uploaderSelect", "uploaderInputs", "counterText", "hasUploader"):
            print(f"    {key:16} = {facts[key]}")
        print(f"    inputs           = {facts['inputs']}")
        print(f"    bodyHead         = {facts['bodyHead'][:180]}")

        handle = cdp.element_handle(
            session,
            "document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]')",
            context_id=ctx)
        if handle is None:
            print("  ❌ 找不到 file input")
            return 1
        session.send("DOM.enable")
        session.set_file_input(handle, [str(p) for p in paths[:4]])
        print(f"\n  已推入 4 张，观察 {args.observe:.0f} 秒…")

        deadline = time.time() + args.observe
        while time.time() < deadline:
            time.sleep(4)
            state = session.evaluate(drivers.PICMAN_PROGRESS, context_id=ctx) or {}
            left = int(deadline - time.time())
            print(f"    剩 {left:>3}s  selected={state.get('selected')} "
                  f"uploading={state.get('uploading')} queued={state.get('queued')} "
                  f"failed={state.get('failed')}")
            if state.get("selected") or state.get("uploading"):
                print("    ✅ 上传启动了")
                break
    finally:
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        session.on_event(None)

        print("\n  ===== 弹层内接口（含失败）=====")
        if not traffic:
            print("    （一条都没有）")
        for kind, extra, url in traffic[:30]:
            print(f"    {kind:14} {extra:20} {url}")
        if len(traffic) > 30:
            print(f"    …还有 {len(traffic) - 30} 条")

        print("\n  ===== JSON 响应体（前 6 条，各 300 字）=====")
        shown = 0
        for rid in json_ids[:40]:
            if shown >= 6:
                break
            url = next((u for r, u in bodies_seen if r == rid), "")
            if not any(k in url.lower() for k in WATCH + ("categor", "album", "user")):
                continue
            try:
                body = session.send("Network.getResponseBody", {"requestId": rid},
                                    timeout=8).get("body") or ""
            except cdp.CdpError:
                continue
            print(f"    --- {url[:120]}")
            print(f"        {body[:300]}")
            shown += 1
        if shown == 0:
            print("    （没有匹配的 JSON 响应）")

        session.close()
        print("\n  已收起弹层（未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

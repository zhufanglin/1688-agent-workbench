"""打开主图弹层，把里面**所有**网络请求（含失败）读出来。

    cd /opt/1688-agent && sudo -u 1688agent backend/.venv/bin/python -u artifacts/probe_dialog_net.py

用来回答一个具体问题：上传弹层的"选择相册"没生成，是哪个接口没回、还是回了错？
不推文件、不改任何值，只开弹层读网络，跑完按 Escape 收起。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp, drivers  # noqa: E402

CDP_PORT = 9222


def main() -> int:
    pages = [p for p in cdp.list_targets(CDP_PORT) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        raise SystemExit("没有 publish.htm 页")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)

    events: list[tuple[str, str, str]] = []
    started: dict[str, str] = {}

    def sink(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Network.requestWillBeSent":
            url = params["request"].get("url", "")
            started[params["requestId"]] = url
            if "picman" in url or "album" in url or "photo" in url or "upload" in url:
                events.append(("REQ", params["request"]["method"], url[:150]))
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            url = resp.get("url", "")
            status = resp.get("status")
            if status >= 400:
                events.append((f"HTTP{status}", "", url[:150]))
            elif "picman" in url or "album" in url or "photo" in url:
                events.append(("RESP", str(status), url[:150]))
        elif method == "Network.loadingFailed":
            url = started.get(params.get("requestId", ""), "?")
            events.append(("FAIL", (params.get("errorText") or "")[:30], url[:150]))

    session.on_event(sink)
    try:
        session.send("Network.enable", {"maxTotalBufferSize": 40_000_000}, timeout=10)
        session.send("Input.dispatchKeyEvent",
                     {"type": "keyDown", "key": "Escape",
                      "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)

        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        print("  已打开主图弹层，观察 20 秒里的网络…")
        time.sleep(20)

        frame_id = session.wait_for_frame("picman.1688.com", timeout=10)
        if frame_id:
            context = session.isolated_context(frame_id, name="net")
            state = session.evaluate(r"""
            (() => {
              const q = s => document.querySelector(s);
              return JSON.stringify({
                ready: document.readyState,
                uploaderBox: !!q('.uploader'),
                select: q('.uploader select') ? q('.uploader select').options.length : -1,
                inputs: document.querySelectorAll('input[type=file]').length,
                bodyHead: (document.body ? document.body.innerText : '').replace(/\s+/g,' ').slice(0, 260),
                albumish: [...document.querySelectorAll('*')]
                  .filter(el => el.children.length === 0 && /相册/.test(el.textContent||'')).length,
              });
            })()
            """, context_id=context)
            print(f"  帧内状态：{state}")
    finally:
        try:
            session.send("Input.dispatchKeyEvent",
                         {"type": "keyDown", "key": "Escape",
                          "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:
            pass
        session.on_event(None)
        session.close()

    print()
    print(f"  相关网络事件 {len(events)} 条：")
    for kind, value, url in events[:25]:
        print(f"    {kind:8} {value:6} {url}")
    if not events:
        print("    （没有相关请求）")
    print("  已收起弹层")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

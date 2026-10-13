"""验证假设：`DOM.setFileInputFiles` 之后**必须手动补发 input+change**，
应用才会把文件收进队列。

Puppeteer 的 `ElementHandle.uploadFile` 就是这么做的 —— 它 setFileInputFiles 之后
一定会再 dispatch 一次 input 与 change。本项目直接用了 CDP 原语，没有这一步。

本脚本只做判别：推入 → 读数 → 补发事件 → 再看计数。
能起来就说明根因是"事件没送到"，跟平台、账号、配额都无关。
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

DISPATCH = """
(() => {
  const input = document.querySelector('.uploader input[type=file]')
             || document.querySelector('input[type=file]');
  if (!input) return JSON.stringify({error: 'no-input'});
  const before = input.files ? input.files.length : -1;
  input.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
  input.dispatchEvent(new Event('change', {bubbles: true, composed: true}));
  return JSON.stringify({filesBefore: before, dispatched: true});
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--prefix", default="13-")
    parser.add_argument("--observe", type=float, default=40.0)
    args = parser.parse_args()

    root = next(p for p in Path("/opt").iterdir() if p.name.startswith("20260723"))
    spec = json.loads(
        Path("/opt/1688-agent/scripts/batch-specs/20260916.json").read_text(encoding="utf-8"))
    item = next(i for i in spec["items"] if i["name"].startswith(args.prefix))
    plan = build_plan(root)
    cand = next(c for c in plan.candidates if c.key == item["candidate"])
    group = cand.main_sets[int(item["main_set_index"])]
    paths = [root / im.relative_path for im in group.images][:4]

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页")
        return 1

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)
    errors: list[str] = []

    def sink(msg: dict) -> None:
        if msg.get("method") == "Runtime.exceptionThrown":
            detail = msg["params"].get("exceptionDetails") or {}
            errors.append(str(detail.get("text"))[:80])

    session.on_event(sink)
    try:
        session.send("Runtime.enable", timeout=10)
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)

        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(8)
        frame_id = session.wait_for_frame("picman.1688.com", timeout=25)
        ctx = session.isolated_context(frame_id, name="dispatcher")
        time.sleep(3)

        handle = cdp.element_handle(
            session,
            "document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]')",
            context_id=ctx)
        session.send("DOM.enable")
        session.set_file_input(handle, [str(p) for p in paths])

        files = session.evaluate(
            "(() => { const i = document.querySelector('input[type=file]');"
            " return i && i.files ? i.files.length : -1; })()", context_id=ctx)
        print(f"  ① 推入后 input.files = {files}（{len(paths)} 张）")

        before = session.evaluate(drivers.PICMAN_PROGRESS, context_id=ctx) or {}
        print(f"  ② 补发事件前计数: {before}")

        print(f"  ③ 补发 input + change …")
        print("     →", session.evaluate(DISPATCH, context_id=ctx))

        deadline = time.time() + args.observe
        started = False
        while time.time() < deadline:
            time.sleep(4)
            state = session.evaluate(drivers.PICMAN_PROGRESS, context_id=ctx) or {}
            print(f"     剩 {int(deadline - time.time()):>3}s  "
                  f"selected={state.get('selected')} uploading={state.get('uploading')} "
                  f"queued={state.get('queued')} failed={state.get('failed')} "
                  f"tips={state.get('tips')}")
            if state.get("selected") or state.get("uploading"):
                started = True
                break

        print()
        print("  " + ("✅ 上传启动了 —— 根因确认：事件没送到，需手动补发"
                      if started else "❌ 补发事件也无效 —— 这个假设被否掉"))
        if errors:
            print("  期间 JS 异常:", errors[:5])
    finally:
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        session.on_event(None)
        session.close()
        print("  已收起弹层（未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

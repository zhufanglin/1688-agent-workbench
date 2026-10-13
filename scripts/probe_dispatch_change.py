"""验证一个假设：主图弹层"推了文件但不上传"，是不是因为 change 事件没被应用收到。

    cd /opt/1688-agent && sudo -u 1688agent backend/.venv/bin/python -u artifacts/probe_dispatch_change.py

做法：按驱动的顺序（点「我的电脑」页签 → 推文件）之后，**手动补发 input+change 事件**，
看平台自己的计数有没有动、有没有发出上传请求。

  动起来了 → 根因就是"程序化设置 files 没有触发应用的处理"，修法在驱动里补这一下。
  还是不动 → 说明不是事件的问题，得往别处查（但这次是有证据的排除，不是猜）。

跑完按 Escape 收起弹层，不改任何值。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.folder_intake import build_plan            # noqa: E402
from app.services.listing_browser import cdp, drivers        # noqa: E402

CDP_PORT = 9222
SPEC = Path("/opt/1688-agent/scripts/batch-specs/20260916.json")
ITEM_PREFIX = sys.argv[1] if len(sys.argv) > 1 else "13-"

DISPATCH = r"""
(() => {
  const input = document.querySelector('.uploader input[type=file]')
             || document.querySelector('input[type=file]');
  if (!input) return 'no-input';
  const before = input.files ? input.files.length : -1;
  input.dispatchEvent(new Event('input', {bubbles: true}));
  input.dispatchEvent(new Event('change', {bubbles: true}));
  return 'dispatched, files=' + before;
})()
"""


def main() -> int:
    root = next(p for p in Path("/opt").iterdir()
                if p.is_dir() and p.name.startswith("20260723"))
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    item = next(i for i in spec["items"] if i["name"].startswith(ITEM_PREFIX))
    plan = build_plan(root)
    candidate = next(c for c in plan.candidates if c.key == item["candidate"])
    group = candidate.main_sets[int(item["main_set_index"])]
    paths = [Path(root) / image.relative_path for image in group.images][:4]
    print(f"  用 {len(paths)} 张：{[p.name for p in paths]}")

    pages = [p for p in cdp.list_targets(CDP_PORT) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        raise SystemExit("没有 publish.htm 页")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)

    traffic: list[str] = []

    def sink(msg: dict) -> None:
        if msg.get("method") == "Network.requestWillBeSent":
            url = (msg["params"]["request"].get("url") or "")
            if any(k in url for k in ("upload", "picman", "photo", "album", "material")):
                traffic.append(url[:120])

    session.on_event(sink)
    try:
        session.send("Network.enable", {"maxTotalBufferSize": 20_000_000}, timeout=10)
        session.send("Input.dispatchKeyEvent",
                     {"type": "keyDown", "key": "Escape",
                      "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)
        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(6)

        frame_id = session.wait_for_frame("picman.1688.com", timeout=20)
        context = session.isolated_context(frame_id, name="probe")
        time.sleep(2)
        print("  点页签：", session.evaluate(
            "(() => { const t = document.querySelector('li.tab-upload');"
            " if (!t) return 'no-tab'; t.click(); return 'ok'; })()", context_id=context))
        time.sleep(3)

        # 推之前先看计数，有个基线
        print("  推之前：", session.evaluate(drivers.PICMAN_PROGRESS, context_id=context))
        handle = cdp.element_handle(
            session, ".uploader input[type=file]", context_id=context)
        session.send("DOM.enable")
        session.set_file_input(handle, [str(p) for p in paths])
        print("  已推入，先静观 12 秒（不补事件）…")
        for step in range(4):
            time.sleep(3)
            print(f"    +{(step + 1) * 3:>2}s {session.evaluate(drivers.PICMAN_PROGRESS, context_id=context)}")

        print("  现在补发 input+change：",
              session.evaluate(DISPATCH, context_id=context))
        print("  补发后再看 18 秒…")
        started = False
        for step in range(6):
            time.sleep(3)
            progress = session.evaluate(drivers.PICMAN_PROGRESS, context_id=context) or {}
            print(f"    +{(step + 1) * 3:>2}s {progress}")
            if (progress.get("selected") or 0) > 0 or (progress.get("uploading") or 0) > 0:
                started = True
                break

        print()
        if started:
            print("  ✅ 补发 change 之后上传启动了 —— 根因就是程序化设 files 没触发应用处理")
        else:
            print("  ❌ 补发 change 也没用 —— 不是事件的问题（这条排除是有证据的）")
        print(f"  相关网络请求 {len(traffic)} 条：")
        for url in traffic[:8]:
            print("    ", url)
    finally:
        try:
            session.send("Input.dispatchKeyEvent",
                         {"type": "keyDown", "key": "Escape",
                          "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:
            pass
        session.on_event(None)
        session.close()
        print("  已收起弹层")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

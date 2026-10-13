"""查清"相册已满"到底卡在哪：目标相册是哪个、一张图能不能过。

已知：图片空间总容量 366 MB / 20480 MB（远未满），但平台明确回「相册已满」。
所以限制在更细的一层。本脚本读两件事：
  A. 弹层里"选择相册"当前选中的是哪一个（应用默认往哪个相册传）
  B. 只推 **1 张** 会不会过 —— 过得了就说明不是硬上限，过不了就是那个相册到顶了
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

ALBUMS = r"""
(() => {
  const label = [...document.querySelectorAll('*')].find(
    el => el.children.length === 0 && (el.textContent || '').includes('选择相册'));
  const box = label ? label.parentElement : document.body;
  const chips = [...box.querySelectorAll('*')]
    .filter(el => el.children.length === 0 && (el.textContent || '').trim())
    .slice(0, 40)
    .map(el => ({
      text: (el.textContent || '').trim().slice(0, 22),
      cls: (el.className || '').toString().slice(0, 50),
      tag: el.tagName,
    }));
  const active = chips.filter(c => /active|selected|cur|check/i.test(c.cls));
  const alertBox = document.querySelector('.tips.error, .tips-error, [class*="tips"][class*="error"]');
  return JSON.stringify({
    chips,
    active,
    alert: alertBox ? (alertBox.innerText || '').replace(/\s+/g, ' ').slice(0, 220) : null,
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--prefix", default="13-")
    parser.add_argument("--count", type=int, default=1)
    args = parser.parse_args()

    root = next(p for p in Path("/opt").iterdir() if p.name.startswith("20260723"))
    spec = json.loads(
        Path("/opt/1688-agent/scripts/batch-specs/20260916.json").read_text(encoding="utf-8"))
    item = next(i for i in spec["items"] if i["name"].startswith(args.prefix))
    plan = build_plan(root)
    cand = next(c for c in plan.candidates if c.key == item["candidate"])
    group = cand.main_sets[int(item["main_set_index"])]
    paths = [root / im.relative_path for im in group.images][:args.count]

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页")
        return 1

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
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
        ctx = session.isolated_context(frame_id, name="albumtarget")
        time.sleep(3)

        info = json.loads(session.evaluate(ALBUMS, context_id=ctx))
        print("  相册区元素（前 40）：")
        for chip in info["chips"]:
            mark = " ★选中?" if chip in info["active"] else ""
            print(f"    <{chip['tag']}> {chip['text']!r:26} cls={chip['cls']!r}{mark}")
        print(f"  当前报错浮层: {info['alert']}")

        handle = cdp.element_handle(
            session,
            "document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]')",
            context_id=ctx)
        session.send("DOM.enable")
        session.set_file_input(handle, [str(p) for p in paths])
        print(f"\n  只推 {len(paths)} 张：{[p.name for p in paths]}")
        for _ in range(7):
            time.sleep(4)
            state = session.evaluate(drivers.PICMAN_PROGRESS, context_id=ctx) or {}
            print(f"    selected={state.get('selected')} uploading={state.get('uploading')} "
                  f"failed={str(state.get('failed'))[:110]}")
            if state.get("selected") or state.get("uploading"):
                print("    ✅ 单张能过")
                break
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

"""诊断（第五轮）：应用收到了 trusted 的 change（带 4 个文件）却不处理，为什么？

上一轮已经证实：`DOM.setFileInputFiles` 会送出 **trusted** 的 input+change、files=4、
而且目标就是那个 input。所以"事件没送到"这条被彻底否掉了。

本轮把剩下的事实一次读全：
  A. 那个 input 是不是被别的东西盖着（`elementFromPoint` 打到谁；disabled/readOnly/pointer-events）
  B. 「选择相册」当前到底选中了哪个相册（应用可能在没选相册时直接 bail）
  C. 推文件前后，帧里有没有出现提示/报错类文案或浮层（应用可能报了错，只是没走 console）
  D. 应用有没有暴露上传相关的全局状态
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

ANATOMY = r"""
(() => {
  const input = document.querySelector('.uploader input[type=file]')
             || document.querySelector('input[type=file]');
  if (!input) return JSON.stringify({error: 'no-input'});
  const r = input.getBoundingClientRect();
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  const top = document.elementFromPoint(cx, cy);
  const cs = getComputedStyle(input);

  // 「选择相册」区域：找出该文案节点，读它附近的可读文本
  const albumLabel = [...document.querySelectorAll('*')].find(
    el => el.children.length === 0 && (el.textContent || '').includes('选择相册'));
  const albumBox = albumLabel ? albumLabel.parentElement : null;

  // 提示/报错类浮层
  const msgs = [...document.querySelectorAll(
      '[class*=error],[class*=Error],[class*=tip],[class*=Tip],[class*=msg],[class*=Msg],'
      + '[class*=warn],[class*=Warn],[class*=toast],[class*=Toast]')]
    .filter(el => (el.innerText || '').trim())
    .slice(0, 10)
    .map(el => ({cls: (el.className || '').toString().slice(0, 44),
                 text: (el.innerText || '').trim().slice(0, 70)}));

  // 全局里像上传状态的东西
  const globals = Object.keys(window).filter(
    k => /upload|picker|album|picman|ibank/i.test(k)).slice(0, 15);

  return JSON.stringify({
    rect: {x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)},
    inputDisabled: !!input.disabled,
    inputReadOnly: !!input.readOnly,
    pointerEvents: cs.pointerEvents,
    visibility: cs.visibility,
    display: cs.display,
    opacity: cs.opacity,
    zIndex: cs.zIndex,
    coveredBy: top ? {tag: top.tagName, cls: (top.className || '').toString().slice(0, 46),
                      isInput: top === input} : null,
    albumLabelText: albumLabel ? (albumLabel.textContent || '').trim().slice(0, 40) : null,
    albumBoxText: albumBox ? (albumBox.innerText || '').replace(/\s+/g, ' ').slice(0, 140) : null,
    msgs,
    globals,
    bodyText: (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').slice(0, 320),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--prefix", default="13-")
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

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)

    def dump(tag: str) -> dict:
        data = json.loads(session.evaluate(ANATOMY, context_id=ctx))
        print(f"\n  ===== {tag} =====")
        for key in ("rect", "inputDisabled", "inputReadOnly", "pointerEvents", "visibility",
                    "display", "opacity", "zIndex"):
            if key in data:
                print(f"    {key:14} = {data[key]}")
        if data.get("coveredBy"):
            cover = data["coveredBy"]
            print(f"    coveredBy      = <{cover['tag']}> cls={cover['cls']!r} 就是它自己={cover['isInput']}")
        print(f"    相册标签        = {data.get('albumLabelText')!r}")
        print(f"    相册区域文本    = {data.get('albumBoxText')!r}")
        if data.get("msgs"):
            print("    提示/报错浮层：")
            for msg in data["msgs"]:
                print(f"      [{msg['cls']}] {msg['text']}")
        print(f"    全局(含 upload/picker/album) = {data.get('globals')}")
        print(f"    正文            = {str(data.get('bodyText'))[:200]}")
        return data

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
        ctx = session.isolated_context(frame_id, name="anatomy")
        time.sleep(3)

        dump("推文件之前")
        handle = cdp.element_handle(
            session,
            "document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]')",
            context_id=ctx)
        session.send("DOM.enable")
        session.set_file_input(handle, [str(p) for p in paths])
        time.sleep(6)
        dump("推入 4 张之后 6 秒")
        time.sleep(10)
        dump("再过 10 秒")
    finally:
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        session.on_event(None)
        session.close()
        print("\n  已收起弹层（未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

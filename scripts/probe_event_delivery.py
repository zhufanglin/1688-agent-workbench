"""诊断（第四轮）：`change` 事件到底有没有落到这个 input 上。

前三轮已排除：
  · 弹层未就绪（相册接口 success、87 个相册已渲染）
  · 推错元素（帧里只有 1 个 file input，驱动推的就是它）
  · 平台侧拒绝（零失败请求、零 JS 异常）
  · 补发事件能救（手动 input+change 也无效）

本轮装一个记录器，把事实一次问清：
  A. `DOM.setFileInputFiles` 之后，input 上有没有触发 change/input，是否 trusted
  B. 手动补发的，记录器收不收得到（验证"记录器本身可用"，避免把假阴性当结论）
  C. 用**真鼠标点击**（带用户手势）点这个 input，浏览器会不会打开文件选择框
     —— 上一轮用 `el.click()` 得到的"没打开"可能是缺用户手势的假阴性

关键判据落在"事件有没有到达元素"上，而不是"应用有没有反应" ——
后者可能是应用自己 bailing（那就是另一条线了）。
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

INSTALL = r"""
(() => {
  const input = document.querySelector('.uploader input[type=file]')
             || document.querySelector('input[type=file]');
  if (!input) return 'no-input';
  window.__evprobe = [];
  const log = (kind) => (e) => {
    window.__evprobe.push({
      kind,
      trusted: e.isTrusted,
      bubbles: e.bubbles,
      files: (e.target && e.target.files) ? e.target.files.length : -1,
      same: e.target === input,
      at: Date.now(),
    });
  };
  input.addEventListener('input', log('input'), true);
  input.addEventListener('change', log('change'), true);
  window.__evprobeInput = input;
  return 'installed';
})()
"""

READ = "JSON.stringify(window.__evprobe || ['(未安装)'])"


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
    chooser: list[dict] = []
    session.on_event(lambda m: chooser.append(m["params"])
                     if m.get("method") == "Page.fileChooserOpened" else None)

    def report(tag: str) -> None:
        raw = session.evaluate(READ, context_id=ctx)
        items = json.loads(raw) if isinstance(raw, str) else raw
        print(f"  [{tag}] 记录到 {len(items) if isinstance(items, list) else '?'} 条事件")
        for rec in (items if isinstance(items, list) else [])[:12]:
            if isinstance(rec, dict):
                print(f"      {rec['kind']:7} trusted={str(rec['trusted']):5} "
                      f"files={rec['files']} 命中本元素={rec['same']}")

    try:
        session.send("Runtime.enable", timeout=10)
        session.send("Page.enable", timeout=10)
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)
        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(8)
        frame_id = session.wait_for_frame("picman.1688.com", timeout=25)
        ctx = session.isolated_context(frame_id, name="evprobe")
        time.sleep(3)

        print(f"  ① 装记录器: {session.evaluate(INSTALL, context_id=ctx)}")
        handle = cdp.element_handle(
            session,
            "document.querySelector('.uploader input[type=file]')"
            " || document.querySelector('input[type=file]')",
            context_id=ctx)
        session.send("DOM.enable")
        session.set_file_input(handle, [str(p) for p in paths])
        time.sleep(3)
        report("A. setFileInputFiles 之后")

        session.evaluate(
            "(() => { const i = window.__evprobeInput;"
            " i.dispatchEvent(new Event('input', {bubbles: true, composed: true}));"
            " i.dispatchEvent(new Event('change', {bubbles: true, composed: true}));"
            " return 'sent'; })()", context_id=ctx)
        time.sleep(2)
        report("B. 手动补发之后（记录器若也收不到，说明补发本身有问题）")

        print()
        print("  ③ 用真鼠标点 input（带用户手势）…")
        session.send("Page.setInterceptFileChooserDialog", {"enabled": True}, timeout=10)
        where = json.loads(session.evaluate(r"""
        (() => {
          const i = document.querySelector('.uploader input[type=file]')
                 || document.querySelector('input[type=file]');
          const r = i.getBoundingClientRect();
          return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2,
                                 w: Math.round(r.width), h: Math.round(r.height),
                                 index: [...document.querySelectorAll('input')].indexOf(i)});
        })()
        """, context_id=ctx))
        print(f"     位置 {where}（坐标是帧内坐标，弹层帧与主文档同尺寸时可直接用）")
        for kind in ("mousePressed", "mouseReleased"):
            session.send("Input.dispatchMouseEvent",
                         {"type": kind, "x": where["x"], "y": where["y"],
                          "button": "left", "clickCount": 1}, timeout=8)
            time.sleep(0.3)
        for _ in range(16):
            if chooser:
                break
            time.sleep(0.5)
        if chooser:
            payload = chooser[-1]
            print(f"     ✅ 文件选择框打开了：backendNodeId={payload.get('backendNodeId')} "
                  f"mode={payload.get('mode')}")
            session.send("DOM.setFileInputFiles",
                         {"files": [str(p) for p in paths],
                          "backendNodeId": payload["backendNodeId"]}, timeout=20)
            time.sleep(3)
            report("C. 经浏览器通道推入之后")
            state = session.evaluate(drivers.PICMAN_PROGRESS, context_id=ctx) or {}
            print(f"     弹层计数: {state}")
        else:
            print("     ❌ 真鼠标点击也没打开文件选择框")
    finally:
        try:
            session.send("Page.setInterceptFileChooserDialog", {"enabled": False}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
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

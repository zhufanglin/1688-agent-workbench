"""探清弹层里那个相册下拉：选项怎么读、选中怎么改、改完能不能读回。

**不推任何文件，所以不会上传、不会占任何相册空间。**
选相册只是改一个 `<select>` 的值 —— 这是零副作用的验证。

要点（前面几轮踩出来的）：相册下拉**不在 `.uploader` 里**，
之前的就绪判据找 `.uploader select` 永远为假，白等 15 秒 —— 所以这里帧内全量找。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp, drivers                  # noqa: E402

INSPECT = r"""
(() => {
  const selects = [...document.querySelectorAll('select')].map((s, i) => ({
    i,
    cls: (s.className || '').slice(0, 40),
    id: s.id || '',
    name: s.name || '',
    options: [...s.options].slice(0, 8).map(o => o.text.trim().slice(0, 22)),
    optionCount: s.options.length,
    selectedIndex: s.selectedIndex,
    selectedText: s.selectedIndex >= 0 ? (s.options[s.selectedIndex] || {}).text : null,
  }));
  return JSON.stringify({selects, count: selects.length});
})()
"""

SET_BY_NAME = """
(() => {
  const name = %s;
  const s = [...document.querySelectorAll('select')].find(
    x => [...x.options].some(o => (o.text || '').trim() === name));
  if (!s) return JSON.stringify({ok: false, reason: 'no-such-option'});
  const idx = [...s.options].findIndex(o => (o.text || '').trim() === name);
  s.selectedIndex = idx;
  s.dispatchEvent(new Event('change', {bubbles: true}));
  return JSON.stringify({ok: true, idx, selectedText: s.options[s.selectedIndex].text,
                         selectedValue: s.value});
})()
"""

READ_BACK = r"""
(() => {
  const s = [...document.querySelectorAll('select')].find(x => x.options.length > 5);
  if (!s) return JSON.stringify({found: false});
  return JSON.stringify({found: true, selectedIndex: s.selectedIndex,
                         selectedText: s.options[s.selectedIndex]
                           ? s.options[s.selectedIndex].text : null});
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--album", required=True, help="要用哪个相册名试选中")
    args = parser.parse_args()

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页（先跑一次批量让执行器把页面留下）")
        return 1
    print(f"  页面 {(target.get('url') or '')[:95]}")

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
        if not frame_id:
            print("  ❌ 弹层帧没出现")
            return 1
        ctx = session.isolated_context(frame_id, name="albumsel")
        time.sleep(4)

        info = json.loads(session.evaluate(INSPECT, context_id=ctx))
        print(f"\n  帧里的 <select> 共 {info['count']} 个：")
        for sel in info["selects"]:
            print(f"    #{sel['i']} cls={sel['cls']!r} id={sel['id']!r} name={sel['name']!r}")
            print(f"         共 {sel['optionCount']} 个选项，当前 selectedIndex={sel['selectedIndex']}"
                  f" → {sel['selectedText']!r}")
            print(f"         前 8 个选项: {sel['options']}")

        print(f"\n  试着选中「{args.album}」：")
        result = json.loads(session.evaluate(SET_BY_NAME % json.dumps(args.album), context_id=ctx))
        print(f"    {result}")
        time.sleep(2)
        print(f"    读回: {session.evaluate(READ_BACK, context_id=ctx)}")
    finally:
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        session.on_event(None)
        session.close()
    print("\n  已收起弹层（未推任何文件，未上传任何东西；未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

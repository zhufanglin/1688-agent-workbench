"""读弹层相册下拉的完整状态：哪些被标了「(已满)」、当前选中的是哪个。

为什么需要这一步：第 13 项用「包装盒定制新款」成功了（回执里有相册名），
紧接着第 14 项又被平台回「相册已满」。两种解释必须先分开：
  A. 那个相册在收下 19 张之后也满了（= 它的上限很小）；
  B. 相册选择没生效（但那样报的会是"配置的相册不在列表里"，不是平台的「相册已满」）。
平台会把满的选项标成「… (已满)」，所以直接读它就能分开这两者。

**只读**：只打开弹层读下拉，不推文件。
"""

from __future__ import annotations

import argparse
import json
import sys
import time

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp, drivers                  # noqa: E402

DUMP = r"""
(() => {
  const select = [...document.querySelectorAll('select')].find(el => el.options.length > 3);
  if (!select) return JSON.stringify({found: false});
  const options = [...select.options].map((o, i) => ({
    i, text: (o.text || '').trim(), full: /已满/.test(o.text || ''),
  }));
  return JSON.stringify({
    found: true,
    count: options.length,
    selectedIndex: select.selectedIndex,
    selectedText: options[select.selectedIndex] ? options[select.selectedIndex].text : null,
    被标满的: options.filter(o => o.full).map(o => o.text),
    我方目标: options.filter(o => o.text.indexOf('包装盒定制新款') >= 0),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    args = parser.parse_args()

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        print("  ❌ 没有 publish.htm 页")
        return 1
    print(f"  页面 {(target.get('url') or '')[:95]}")

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)
        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(9)
        frame_id = session.wait_for_frame("picman.1688.com", timeout=25)
        if not frame_id:
            print("  ❌ 弹层帧没出现")
            return 1
        ctx = session.isolated_context(frame_id, name="albumdump")
        time.sleep(4)
        data = json.loads(session.evaluate(DUMP, context_id=ctx))
        if not data.get("found"):
            print("  ❌ 没读到相册下拉")
            return 1
        print(f"  选项总数     : {data['count']}")
        print(f"  当前选中     : index={data['selectedIndex']} → {data['selectedText']!r}")
        print(f"  被标「已满」的: {data['被标满的']}")
        print(f"  我方目标相册 : {data['我方目标']}")
    finally:
        try:
            session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                    "windowsVirtualKeyCode": 27,
                                                    "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:                                            # noqa: BLE001
            pass
        session.close()
    print("\n  已收起弹层（只读，未推文件；未关标签页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

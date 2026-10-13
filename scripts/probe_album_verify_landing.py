"""核实第 13 项那 19 张图**实际落到哪个相册** —— 只看下拉的值不够。

之前的验证有漏洞：我只核对了"下拉被切到了「包装盒定制新款」"（读回一致），
但**没有核对图片真的落进去了**。"选了"和"传到了"是两件事。

本脚本两步：
  ① 从弹层下拉里取「包装盒定制新款」的 option.value（实测 value 就是 album_id）；
  ② 直接打开该相册页，读「共 N 张图片 / 还可上传 M 张」。
     - 若 N 从 11 涨到 ~30、还可上传 > 0 → 切换真的生效，那第 14 项的失败另有原因；
     - 若 N 仍是 11 → 切换只改了界面、没改实际落点（那才是真因）。

**只读**：只读下拉与相册页，不推文件、不删任何东西。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp, drivers                  # noqa: E402

TARGET = "\u5305\u88c5\u76d2\u5b9a\u5236\u65b0\u6b3e"       # 包装盒定制新款

VALUE_OF = """
(() => {
  const name = %s;
  const select = [...document.querySelectorAll('select')].find(el => el.options.length > 3);
  if (!select) return JSON.stringify({found: false});
  const option = [...select.options].find(o => (o.text || '').trim() === name);
  return JSON.stringify({found: !!option, value: option ? option.value : null,
                         selected: select.selectedIndex,
                         selectedText: select.options[select.selectedIndex]
                           ? select.options[select.selectedIndex].text : null});
})()
""" % json.dumps(TARGET)

ALBUM_PAGE = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  const count = txt.match(/共\s*(\d+)\s*张图片/);
  const left = txt.match(/还可上传\s*(\d+)\s*张/);
  const dates = txt.match(/\d{4}-\d{2}-\d{2}/g) || [];
  const hist = {};
  dates.forEach(d => { hist[d] = (hist[d] || 0) + 1; });
  return JSON.stringify({
    url: location.href.slice(0, 120),
    count: count ? Number(count[1]) : null,
    canStillUpload: left ? Number(left[1]) : null,
    dateHist: hist,
    head: txt.slice(0, 260),
  });
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    args = parser.parse_args()

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    publish = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not publish:
        print("  ❌ 没有 publish.htm 页")
        return 1

    album_id = None
    session = cdp.CdpSession(publish["webSocketDebuggerUrl"], timeout=60.0)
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
        ctx = session.isolated_context(frame_id, name="albumid")
        time.sleep(4)
        info = json.loads(session.evaluate(VALUE_OF, context_id=ctx))
        print(f"  下拉里的目标相册: {info}")
        album_id = info.get("value")
        session.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                "windowsVirtualKeyCode": 27,
                                                "nativeVirtualKeyCode": 27}, timeout=6)
    finally:
        session.close()

    if not album_id:
        print("  ❌ 拿不到 album_id，无法继续")
        return 1

    url = f"https://picman.1688.com/album/image_list.htm?album_id={album_id}"
    print(f"\n  打开 {url}")
    target = cdp.open_tab(args.port, url)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    try:
        for _ in range(3):
            time.sleep(12)
            data = json.loads(session.evaluate(ALBUM_PAGE))
            if data["count"] is not None or "张图片" in data["head"]:
                break
        print(f"  落地 {data['url']}")
        print(f"  **共 {data['count']} 张图片   还可上传 {data['canStillUpload']} 张**")
        print(f"  本页日期分布: {data['dateHist']}")
        print(f"  正文: {data['head'][:220]}")
    finally:
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
        except Exception:                                            # noqa: BLE001
            pass
    print("\n  已关掉自己开的标签页（只读，未做任何删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""只读探查：点开一个属性下拉后，选项到底渲染在什么标记里。

背景：`ATTR_OPTIONS` 只认 `.next-overlay-wrapper / .next-menu / .ant-select-dropdown`，
而实测这 7 项一个候选都读不到（写入时却能靠"打字过滤"找到选项）。
要么弹层不在这些类名里，要么点了不弹、得先聚焦打字。
本脚本**只点开 + 读 DOM**，不改任何值，读完按 Escape 收起。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import ATTR_CATALOG, attr_control  # noqa: E402

CDP_PORT = 9222

# 点开之后：把所有"可见"的元素里文本恰好是「是」「否」的找出来，连它的祖先类名一起报。
PROBE = r"""
(() => {
  const hits = [];
  for (const el of document.querySelectorAll('*')) {
    const text = (el.textContent || '').trim();
    if (text !== '是' && text !== '否') continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const chain = [];
    let node = el;
    for (let i = 0; i < 4 && node; i += 1) {
      chain.push(node.tagName + '.' + String(node.className || '').slice(0, 34));
      node = node.parentElement;
    }
    hits.push(chain.join('  <  '));
    if (hits.length >= 6) break;
  }
  const overlays = [...document.querySelectorAll('[class*=overlay],[class*=dropdown],[class*=popup],[class*=menu]')]
    .filter((el) => { const r = el.getBoundingClientRect();
                      return r.width > 0 && r.height > 0 && r.height < 600; })
    .slice(0, 8)
    .map((el) => el.tagName + '.' + String(el.className).slice(0, 50)
                 + ' (' + Math.round(el.getBoundingClientRect().height) + 'px)');
  return JSON.stringify({hits: hits, visible_overlays: overlays}, null, 1);
})()
"""


def main() -> None:
    publish = [
        t for t in cdp.list_targets(CDP_PORT)
        if t.get("type") == "page" and "draftId=" in t.get("url", "")
    ]
    if not publish:
        raise SystemExit("没有打开的草稿页")
    session = cdp.CdpSession(publish[0]["webSocketDebuggerUrl"], timeout=40)
    print("草稿页:", publish[0]["url"][:90])

    catalog = session.evaluate(ATTR_CATALOG)
    target = next((item for item in catalog if item.get("name") == "是否进口"), None)
    print("目标属性:", target)
    if not target:
        session.close()
        return

    session.evaluate(f"(() => {{ const el = {attr_control(target['id'])};"
                     f" el && el.scrollIntoView({{block: 'center'}}); return true; }})()")
    time.sleep(1.0)
    box = cdp.element_center(session, attr_control(target["id"]))
    print("点的坐标:", round(box["x"]), round(box["y"]))
    session.click(box["x"], box["y"])
    time.sleep(2.5)
    print("点开 2.5 秒后：")
    print(session.evaluate(PROBE))

    # 再补一次 ↓（有些组合框点一下只聚焦）
    for kind in ("rawKeyDown", "keyUp"):
        session.send("Input.dispatchKeyEvent", {
            "type": kind, "key": "ArrowDown", "code": "ArrowDown",
            "windowsVirtualKeyCode": 40, "nativeVirtualKeyCode": 40,
        })
    time.sleep(2.0)
    print("补按 ↓ 之后：")
    print(session.evaluate(PROBE))

    for kind in ("rawKeyDown", "keyUp"):
        session.send("Input.dispatchKeyEvent", {
            "type": kind, "key": "Escape", "code": "Escape",
            "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27,
        })
    session.close()


if __name__ == "__main__":
    main()

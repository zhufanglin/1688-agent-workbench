"""点开一个类目属性下拉，截图并 dump 浮层结构（诊断用）。

背景：按 `.next-select` 点击后读不到任何浮层。可能是点击没打开，
也可能浮层用了没猜到的容器。这里一次性把两种可能都验掉：
点开 → 截图（人眼可看）→ 列出所有 `position: fixed` / 高 z-index 的可见元素。

用法：python scripts/probe_dropdown_open.py --attr-id 894 --name 工艺
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
READY_PROBE = "!!document.querySelector('#saveDraftButton')"

OVERLAYS = r"""
(() => {
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const style = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (r.width < 60 || r.height < 24) continue;
    const fixedish = style.position === 'fixed' || style.position === 'absolute';
    const highZ = parseInt(style.zIndex || '0', 10) >= 100;
    if (!fixedish && !highZ) continue;
    const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
    if (!text || text.length > 200) continue;
    out.push({
      tag: el.tagName,
      cls: String(el.className || '').slice(0, 70),
      z: style.zIndex,
      pos: style.position,
      w: Math.round(r.width), h: Math.round(r.height),
      x: Math.round(r.x), y: Math.round(r.y),
      items: el.querySelectorAll('li').length,
      text: text.slice(0, 120),
    });
    if (out.length >= 12) break;
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='点开属性下拉并诊断')
    parser.add_argument('--attr-id', required=True, help='属性 id，如 894')
    parser.add_argument('--name', default='', help='属性名（只用于打印）')
    parser.add_argument('--shot', default='artifacts/dropdown-open.png')
    args = parser.parse_args()

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print('已连接 ' + target['id'][:8])
    session.send('Page.bringToFront', timeout=10)
    time.sleep(0.8)

    finder = ("document.querySelector('.decorate-cat-prop[cat-prop-id=\"%s\"] .next-select')"
              % args.attr_id)
    box = cdp.element_center(session, finder)
    print('「%s」下拉位置：(%d, %d)' % (args.name or args.attr_id, box['x'], box['y']))
    session.click(box['x'], box['y'])
    time.sleep(2.5)

    overlays = session.evaluate(OVERLAYS) or []
    print('浮层候选 ' + str(len(overlays)) + ' 个：')
    for item in overlays:
        print('  {} .{} z={} {} {}x{} @({},{}) li={} | {}'.format(
            item['tag'], item['cls'][:50], item['z'], item['pos'],
            item['w'], item['h'], item['x'], item['y'], item['items'], item['text'][:70]))

    data = session.screenshot(timeout=30)
    out = Path(args.shot)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print('截图：' + str(out))

    # 看完就关掉，不选任何值
    for kind in ('rawKeyDown', 'keyUp'):
        session.send('Input.dispatchKeyEvent', {
            'type': kind, 'key': 'Escape', 'code': 'Escape',
            'windowsVirtualKeyCode': 27, 'nativeVirtualKeyCode': 27})
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""关掉 picman 图片弹层（多策略兜底）。

弹层挡着页面会污染后续操作，也会影响下一次运行，所以自动化流程里
"失败/结束后关弹层"是必须的收尾。实测单纯按文本找「关闭」不一定命中，
这里按可靠性依次试：精确文本 → close 类元素 → Escape 键。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
PICMAN = 'picman.1688.com'

CANDIDATES = r"""
(() => {
  const out = [];
  for (const el of document.querySelectorAll('a,button,span,i,div,em')) {
    const cls = String(el.className || '');
    const txt = (el.textContent || '').trim();
    const r = el.getBoundingClientRect();
    const hit = (txt === '关闭' || txt === '×' || txt === '✕')
             || (/close/i.test(cls) && r.width > 0 && r.width < 60);
    if (!hit) continue;
    if (r.width === 0 || r.height === 0) continue;
    out.push({
      tag: el.tagName.toLowerCase(),
      cls: cls.slice(0, 60),
      txt: txt.slice(0, 8),
      x: Math.round(r.x + r.width / 2),
      y: Math.round(r.y + r.height / 2),
      w: Math.round(r.width), h: Math.round(r.height),
    });
    if (out.length >= 15) break;
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', None or
                                           "document.readyState === 'complete'")
    print(f'已连接 {target["id"][:8]}')
    session.send('Page.bringToFront', timeout=10)
    time.sleep(0.6)

    frame = session.wait_for_frame(PICMAN, timeout=6)
    if not frame:
        print('弹层已经不在了，无需处理')
        session.close()
        return 0

    print('弹层还在，开始找关闭入口')
    candidates = session.evaluate(CANDIDATES) or []
    print(json.dumps(candidates[:8], ensure_ascii=False, indent=2))

    # 策略 1/2：点候选元素（优先小的、像关闭按钮的）
    for item in sorted(candidates, key=lambda c: c['w'] * c['h']):
        try:
            session.click(item['x'], item['y'])
            time.sleep(1.2)
            if not session.wait_for_frame(PICMAN, timeout=3):
                print(f'已关闭（点了 {item["tag"]}.{item["cls"]!r}）')
                session.close()
                return 0
        except cdp.CdpError as error:
            print(f'  点 {item["cls"][:30]!r} 失败：{error}')

    # 策略 3：Escape
    print('候选都没生效，试 Escape')
    for kind in ('rawKeyDown', 'keyUp'):
        session.send('Input.dispatchKeyEvent', {
            'type': kind, 'key': 'Escape', 'code': 'Escape',
            'windowsVirtualKeyCode': 27, 'nativeVirtualKeyCode': 27,
        })
    time.sleep(1.5)
    if not session.wait_for_frame(PICMAN, timeout=4):
        print('已用 Escape 关闭')
    else:
        print('自动关闭仍未成功，请在 Chrome 窗口里手工点掉弹层')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

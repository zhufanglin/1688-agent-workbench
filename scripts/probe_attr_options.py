"""读类目属性里下拉项的可选值列表（只读，不选中任何值）。

为什么要读：知道"风格"这一栏存在还不够，得知道它**允许填哪几个值**。
平台的属性值绝大多数是固定选项，自己写的词填不进去；而如果乱填，
这个属性参与的搜索筛选就会把你分到错误的类目里。

做法：逐个点开 `.next-select` → 读浮层里的选项 → 按 Escape 关掉，一个值都不选。
每一步都关干净，避免下拉浮层叠着挡住下一个。

注意 1688 的下拉有两种：
  - 纯选择：点开就是固定选项列表
  - 可搜索（auto-complete）：点开后需要输入才有候选，`placeholder` 常见
    "如无合适选项可直接输入填写" —— 这种要额外记录"允许自由输入"。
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

LIST_SELECTS = r"""
(() => {
  const out = [];
  for (const item of document.querySelectorAll('.decorate-cat-prop')) {
    if ((item.getAttribute('cat-prop-type') || '') !== 'select') continue;
    const labelEl = item.querySelector('.ind-label-span') || item.querySelector('.nak-label');
    const name = labelEl ? (labelEl.textContent || '').replace(/\s+/g, '').trim() : '';
    if (!name) continue;
    const input = item.querySelector('input');
    out.push({
      id: item.getAttribute('cat-prop-id') || '',
      name: name,
      placeholder: input ? (input.getAttribute('placeholder') || '') : '',
    });
  }
  return out;
})()
"""

READ_OPTIONS = r"""
(() => {
  const panels = [...document.querySelectorAll(
    '.next-select-menu, .next-menu, .next-overlay-inner, [class*=dropdown], [class*=overlay]'
  )].filter(p => {
    const cls = String(p.className || '');
    const r = p.getBoundingClientRect();
    if (r.width < 60 || r.height < 20) return false;
    if (cls.indexOf('hidden') >= 0 || cls.indexOf('close') >= 0) return false;
    return true;
  });
  const panel = panels[panels.length - 1];
  if (!panel) return { found: false, options: [] };
  const raw = [...panel.querySelectorAll('li, .next-menu-item, .next-menu-item-text')]
    .map(e => (e.textContent || '').replace(/\s+/g, ' ').trim())
    .filter(t => t && t.length <= 40);
  const options = [...new Set(raw)];
  return {
    found: true,
    cls: String(panel.className || '').slice(0, 60),
    count: options.length,
    options: options.slice(0, 100),
  };
})()
"""


def press_escape(session) -> None:
    for kind in ('rawKeyDown', 'keyUp'):
        session.send('Input.dispatchKeyEvent', {
            'type': kind, 'key': 'Escape', 'code': 'Escape',
            'windowsVirtualKeyCode': 27, 'nativeVirtualKeyCode': 27,
        })
    time.sleep(0.6)


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='读下拉属性的可选值')
    parser.add_argument('--json', dest='json_path', help='把结果写成 JSON')
    parser.add_argument('--limit', type=int, default=40, help='最多处理多少个下拉')
    args = parser.parse_args()

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print('已连接 ' + target['id'][:8])
    session.send('Page.bringToFront', timeout=10)
    time.sleep(0.8)

    selects = session.evaluate(LIST_SELECTS) or []
    print('下拉属性共 ' + str(len(selects)) + ' 个')
    print()

    results = []
    for index, item in enumerate(selects[:args.limit], 1):
        finder = ("document.querySelector('.decorate-cat-prop[cat-prop-id=\"%s\"] .next-select')"
                  % item['id'])
        entry = dict(item)
        entry['options'] = []
        entry['note'] = ''
        try:
            box = cdp.element_center(session, finder)
            session.click(box['x'], box['y'])
            time.sleep(0.8)
            # 这类属性是"可搜索下拉"：点击只聚焦，要按键才展开候选。
            # 实测点开看到的是带 placeholder「如无合适选项可直接输入填写」的输入框，
            # 没有下拉箭头，也不弹面板。
            for kind in ('rawKeyDown', 'char', 'keyUp'):
                session.send('Input.dispatchKeyEvent', {
                    'type': kind, 'key': 'ArrowDown', 'code': 'ArrowDown',
                    'windowsVirtualKeyCode': 40, 'nativeVirtualKeyCode': 40})
            time.sleep(1.6)
            data = session.evaluate(READ_OPTIONS) or {}
            if data.get('found'):
                entry['options'] = data.get('options') or []
            else:
                entry['note'] = '按键后仍无候选面板'
        except cdp.CdpError as error:
            entry['note'] = str(error)[:80]
        finally:
            press_escape(session)

        free = '可自由输入' if '直接输入' in (item.get('placeholder') or '') else ''
        entry['free_input'] = bool(free)
        print('{:>2}. {:<12} 选项 {} 个 {}{}'.format(
            index, item['name'], len(entry['options']), free,
            ('｜' + entry['note']) if entry['note'] else ''))
        if entry['options']:
            print('      ' + '、'.join(entry['options'][:14]))
        results.append(entry)

    if args.json_path:
        Path(args.json_path).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        print()
        print('JSON 已写入 ' + args.json_path)

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

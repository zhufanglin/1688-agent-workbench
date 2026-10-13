"""读 1688 发布页的类目属性（只读）。

实测结构（两版发布页共用同一套类名）：

    <div class="decorate-cat-prop" cat-prop-type="input" cat-prop-id="2176">
      <div class="nak-label"><span class="ind-label-span">品牌</span></div>
      <div class="nak-content"><input value="abuson/阿布森" maxlength="50"></div>
    </div>
    <div class="decorate-cat-prop" cat-prop-type="select" cat-prop-id="244">
      <div class="nak-label"><span class="ind-label-span">风格</span></div>
      … next-select …
    </div>

**关键：`.decorate-cat-prop` 是"每个属性项"本身，不是装属性的容器。**
用 `querySelector` 只会拿到第一个属性（实测就只读到「材质」一条），必须用
`querySelectorAll` 遍历。`cat-prop-id` 是平台给的稳定编号，比按名字匹配可靠。

读三样：属性名（含必填星号）、控件类型（input/select）、当前值。
拿到这些才能建"属性模板"；要判断某个值能不能填，还得进一步读下拉的可选值列表。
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
# 换类目后进的是 industry/publish.htm，会长期停在 'interactive'，
# 用 readyState === 'complete' 当门槛会一直判"未渲染表单"。
READY_PROBE = "!!document.querySelector('#saveDraftButton')"

READ_PROPS = r"""
(() => {
  const out = { categoryPath: null, items: [], total: 0 };
  const namer = document.querySelector('.module-cat-namer');
  if (namer) {
    out.categoryPath = (namer.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 140);
  }
  const nodes = document.querySelectorAll('.decorate-cat-prop');
  out.total = nodes.length;
  for (const item of nodes) {
    const labelWrap = item.querySelector('.nak-label');
    const labelEl = item.querySelector('.ind-label-span') || labelWrap;
    const name = labelEl ? (labelEl.textContent || '').replace(/\s+/g, '').trim() : '';
    if (!name) continue;
    const star = labelWrap ? labelWrap.querySelector('em') : null;
    const required = !!star && (star.textContent || '').indexOf('*') >= 0;
    const picked = [...item.querySelectorAll('.next-select-values em')]
      .map(e => (e.textContent || '').trim()).filter(Boolean);
    const typed = [...item.querySelectorAll('input')]
      .map(i => (i.value || '').trim()).filter(Boolean);
    out.items.push({
      id: item.getAttribute('cat-prop-id') || '',
      name: name,
      kind: item.getAttribute('cat-prop-type') || '',
      required: required,
      value: (picked.length ? picked : typed).slice(0, 6),
    });
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='读发布页类目属性')
    parser.add_argument('--json', dest='json_path', help='把结果写成 JSON')
    args = parser.parse_args()

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print('已连接 ' + target['id'][:8])
    session.send('Page.bringToFront', timeout=10)
    time.sleep(0.8)

    result = session.evaluate(READ_PROPS) or {}
    print('类目：' + str(result.get('categoryPath') or '（读不到）'))
    print('属性项总数：' + str(result.get('total')))
    print()

    items = result.get('items') or []
    print('读到 ' + str(len(items)) + ' 条属性：')
    for index, item in enumerate(items, 1):
        flag = '必填' if item['required'] else '选填'
        kind = {'input': '输入', 'select': '下拉'}.get(item['kind'], item['kind'] or '?')
        value = ' / '.join(item['value']) if item['value'] else '（空）'
        print('  {:>2}. {:<10} [{}·{}] id={:<6} {}'.format(
            index, item['name'], flag, kind, item['id'], value))

    if args.json_path:
        Path(args.json_path).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print()
        print('JSON 已写入 ' + args.json_path)
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

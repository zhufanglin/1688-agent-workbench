"""读发布页「产品属性」区：属性名、控件类型、当前值。

换类目之后进的是 `industry/publish.htm`，属性结构和 `popular/publish.htm` 不一样：
那边是 `.decorate-cat-prop` + `.cat-prop-label`，这边是普通 `<label>` +
`.next-select-values em`。所以不能一套选择器走天下，得按页面分别处理。

读这个是为了建"属性模板"：拿到属性名之后，还要拿到每个下拉的**可选值列表**，
才知道哪些值能填、哪些填了平台不认。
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
# 换类目后的 industry/publish.htm 会长期停在 interactive，别用 readyState 当门槛
READY_PROBE = "!!document.querySelector('#saveDraftButton')"

CATEGORY = r"""
(() => {
  const el = document.querySelector('.module-cat-namer');
  return el ? (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120) : '（读不到）';
})()
"""

READ_ATTRS = r"""
(() => {
  const out = [];
  for (const label of document.querySelectorAll('label')) {
    const name = (label.textContent || '').replace(/\s+/g, '').trim();
    if (!name || name.length > 18) continue;
    let box = label.parentElement;
    for (let i = 0; i < 5 && box; i++) {
      if (box.querySelectorAll('input').length) break;
      box = box.parentElement;
    }
    if (!box) continue;
    const picked = [...box.querySelectorAll('.next-select-values em')]
      .map(e => (e.textContent || '').trim()).filter(Boolean);
    const typed = [...box.querySelectorAll('input')]
      .map(i => (i.value || '').trim()).filter(Boolean);
    const kind = box.querySelector('.next-select') ? 'select' : (typed.length ? 'input' : 'none');
    const value = (picked.length ? picked : typed).slice(0, 4).join(' / ') || '（空）';
    out.push({ name: name, kind: kind, value: value });
    if (out.length >= 60) break;
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='读产品属性区')
    parser.add_argument('--json', dest='json_path', help='把结果写成 JSON')
    parser.add_argument('--dump', action='store_true',
                        help='dump「产品属性」模块的内部 HTML（排查结构用）')
    parser.add_argument('--dump-chars', type=int, default=3000)
    args = parser.parse_args()

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print('已连接 ' + target['id'][:8])
    session.send('Page.bringToFront', timeout=10)
    time.sleep(0.8)
    print('类目：' + str(session.evaluate(CATEGORY)))
    print()

    if args.dump:
        html = session.evaluate(
            "(() => {"
            " const blocks = [...document.querySelectorAll('.module-block')];"
            " const hit = blocks.filter(b => {"
            "   const t = b.querySelector('.module-block-title');"
            "   return t && (t.textContent || '').indexOf('基础信息模板') >= 0; })[0];"
            " if (!hit) return '未找到产品属性模块';"
            " const content = hit.querySelector('.module-block-content') || hit;"
            " return content.innerHTML.slice(0, %d); })()" % args.dump_chars)
        print(html)
        session.close()
        return 0

    rows = session.evaluate(READ_ATTRS) or []
    print('读到 ' + str(len(rows)) + ' 条属性：')
    for index, item in enumerate(rows, 1):
        print('  {:>2}. {}  [{}]  {}'.format(
            index, item['name'], item['kind'], item['value']))

    if args.json_path:
        Path(args.json_path).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        print()
        print('JSON 已写入 ' + args.json_path)
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

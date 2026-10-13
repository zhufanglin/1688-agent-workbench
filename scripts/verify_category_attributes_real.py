"""真机验证：类目属性自动填充（走生产代码 CdpBrowserDriver.write_category_attributes）。

做法：在当前草稿页上把「材质」改成一个**它在平台选项里的另一个值**，读回确认，
再改回原值 —— 一来一回能证明"写入真的生效"，而且**页面最后回到我们进来时的样子**。

改的只是页面上未保存的表单值：不点保存、不点发布。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402
from app.services.listing_browser.paths import fixture_snapshot  # noqa: E402

PORT = 9222
TARGET_ID = '287'          # 材质
PROBE_VALUE = '羊毛毡'
RESTORE_VALUE = 'PVC'

LIST_ATTRS = r"""
(() => {
  const out = [];
  for (const item of document.querySelectorAll('.decorate-cat-prop')) {
    const label = item.querySelector('.cat-prop-label');
    out.push({
      id: item.getAttribute('cat-prop-id'),
      name: label ? (label.textContent || '').replace(/\s+/g, '') : null,
      value: [...item.querySelectorAll('.next-select-values em')]
        .map(e => (e.textContent || '').trim()).filter(Boolean).join(' / ')
        || [...item.querySelectorAll('input')].map(i => (i.value || '').trim()).filter(Boolean).join(' / '),
    });
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    draft_id = fixture_snapshot().get('draft_id')
    driver = CdpBrowserDriver(PORT, draft_id)
    available, message = driver.available()
    print(f'驱动：{message}')
    if not available:
        return 1

    try:
        driver.attach(draft_id)
        driver.reload()

        attrs = driver._page().evaluate(LIST_ATTRS) or []   # noqa: SLF001 - 诊断用
        print(f'页面上 {len(attrs)} 条属性：')
        for item in attrs:
            mark = ' ←' if item['id'] == TARGET_ID else ''
            print(f"  {item['id']:>9}  {item['name'] or '?':<14} {item['value']!r}{mark}")

        target = next((a for a in attrs if a['id'] == TARGET_ID), None)
        if target is None:
            print(f'页面上没有编号 {TARGET_ID} 的属性，换个思路再验')
            return 1
        original = target['value']
        print()
        print(f"将把「{target['name']}」从 {original!r} 改成 {PROBE_VALUE!r}，再改回 {RESTORE_VALUE!r}")

        print()
        print('=== 第一程：写入 ===')
        started = time.time()
        first = driver.write_category_attributes([
            {'id': TARGET_ID, 'name': target['name'], 'value': PROBE_VALUE},
        ])
        print(f"  用时 {time.time() - started:.1f}s")
        print(f"  状态：{first.get('status')}")
        print(f"  说明：{first.get('detail')}")
        after_write = driver.read_attribute(TARGET_ID)
        print(f"  页面读回：{after_write!r}")

        print()
        print('=== 第二程：还原 ===')
        second = driver.write_category_attributes([
            {'id': TARGET_ID, 'name': target['name'], 'value': RESTORE_VALUE},
        ])
        print(f"  状态：{second.get('status')}")
        print(f"  说明：{second.get('detail')}")
        after_restore = driver.read_attribute(TARGET_ID)
        print(f"  页面读回：{after_restore!r}")

        print()
        print('=== 判定 ===')
        wrote = first.get('status') == 'passed' and after_write == PROBE_VALUE
        restored = second.get('status') == 'passed' and after_restore == RESTORE_VALUE
        print(f"  写入生效：{'是' if wrote else '否'}")
        print(f"  已还原：{'是' if restored else '否'}")
        print('  未保存草稿、未发布 —— 属性改动只存在于页面内存里')
        return 0 if (wrote and restored) else 1
    finally:
        driver.close()


if __name__ == '__main__':
    raise SystemExit(main())

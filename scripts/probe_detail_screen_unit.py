"""诊断：详情预览区里，"一屏一块"的元素到底是哪一类。

已经确认：插入的图会落库（保存+重载后服务端那份从 10 张变 15 张），
但 TinyMCE 的 `getContent()` 是**打开抽屉时的快照**，插入后不刷新，
所以拿它当"插入后有没有生效"的判据会得出假失败。

需要找一个插入后立刻就能反映出来的页面事实。做法：把详情区里所有带
图片背景的元素按 class 归类，看哪一类的数量像"屏数"。
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
DRAFT = '6aa66093e4b0b49e2e8873c4'
FORM_READY = ("!!([...document.querySelectorAll('input,textarea')]"
              ".find(el => (el.placeholder || '').includes('产品名称')))")

GROUP = r"""
(() => {
  const host = document.querySelector('.description-editor');
  if (!host) return { error: 'no description-editor' };
  const byClass = {};
  const details = [];
  for (const el of host.querySelectorAll('*')) {
    const bg = getComputedStyle(el).backgroundImage || '';
    const img = el.querySelector(':scope > img');
    const src = (img && img.src) || (/url\(/.test(bg) ? bg : '');
    if (!/alicdn|cbu01/.test(src)) continue;
    const cls = String(el.className || '(no-class)').split(/\s+/).slice(0, 3).join('.');
    byClass[cls] = (byClass[cls] || 0) + 1;
    if (details.length < 20) {
      details.push({ cls: cls.slice(0, 54),
                     src: src.replace(/.*\//, '').slice(0, 40),
                     tag: el.tagName.toLowerCase() });
    }
  }
  // TinyMCE 内容里的图（服务端那一份的快照）
  const eds = (window.tinymce && window.tinymce.editors) || [];
  let html = '';
  try { html = eds[0] ? (eds[0].getContent() || '') : ''; } catch (e) { html = ''; }

  // 预览区（左侧那一栏）自己的容器
  const preview = host.querySelector('.new-editor-preview');
  const previewOutline = preview
    ? [...preview.children].map(c => ({
        cls: String(c.className || '').slice(0, 46),
        children: c.children.length,
        bgCount: (() => { let n = 0;
          for (const e of c.querySelectorAll('*')) {
            if (/alicdn|cbu01/.test(getComputedStyle(e).backgroundImage || '')) n += 1;
          } return n; })(),
      }))
    : [];

  return {
    tinymceImgs: (html.match(/<img\b/gi) || []).length,
    totalCdnNodes: details.length,
    countByClass: byClass,
    samples: details,
    previewOutline: previewOutline,
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    _target, session = cdp.pick_healthy_page(PORT, f'draftId={DRAFT}', FORM_READY)
    session.send('Page.bringToFront', timeout=8)
    time.sleep(1.0)

    state = session.evaluate(GROUP) or {}
    print(f"TinyMCE 快照里的图数：{state.get('tinymceImgs')}")
    print()
    print('=== 详情区里带 CDN 图背景的元素，按 class 归类 ===')
    for cls, count in sorted((state.get('countByClass') or {}).items(),
                             key=lambda item: -item[1]):
        print(f'  {count:>4} 个  .{cls}')
    print()
    print('=== 样本（前 20 个）===')
    for item in (state.get('samples') or []):
        print(f"  <{item['tag']}> .{item['cls']!r:54} ...{item['src']}")
    print()
    print('=== .new-editor-preview 的结构 ===')
    for item in (state.get('previewOutline') or []):
        print(f"  .{item['cls']!r:50} 子={item['children']} 带图背景={item['bgCount']}")

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

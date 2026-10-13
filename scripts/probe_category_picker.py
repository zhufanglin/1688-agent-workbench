"""打开 1688 发布页的「修改类目」选择器，看它的结构（只读，不提交）。

目的：把草稿类目从「玩具公仔/玩偶」改成包装类，好读出包装类的类目属性清单。
类目属性只有选定类目后才会渲染出来，所以想拿到包装类的属性，就得先切过去。

这一步只看不点：打开选择器、dump 结构、报告，不确认任何选择。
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
READY_PROBE = "document.readyState === 'complete' && !!document.querySelector('#saveDraftButton')"
MODIFY_LINK = ("[...document.querySelectorAll('a,span,button')]"
               ".filter(e => (e.textContent || '').trim() === '修改类目')[0]")

CATEGORY_PATH = r"""
(() => {
  const namer = document.querySelector('.module-cat-namer');
  return namer ? (namer.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 140) : 'none';
})()
"""

MODIFY_LINK_DETAIL = r"""
(() => {
  const el = [...document.querySelectorAll('a,span,button,div')]
    .filter(e => (e.textContent || '').trim() === '修改类目')[0];
  if (!el) return 'not found';
  return {
    tag: el.tagName,
    cls: String(el.className || '').slice(0, 60),
    href: el.getAttribute('href'),
    id: el.id || '',
    parentTag: el.parentElement ? el.parentElement.tagName : '',
    parentCls: el.parentElement ? String(el.parentElement.className || '').slice(0, 60) : '',
    parentText: el.parentElement ? (el.parentElement.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100) : '',
  };
})()
"""

DIALOGS = r"""
(() => {
  const out = [];
  const selector = '.next-dialog, .ui-dialog, [class*=dialog], [class*=cascader], [class*=category]';
  for (const el of document.querySelectorAll(selector)) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 200 || rect.height < 80) continue;
    const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
    out.push({
      cls: String(el.className || '').slice(0, 70),
      w: Math.round(rect.width), h: Math.round(rect.height),
      inputs: el.querySelectorAll('input').length,
      tabs: [...el.querySelectorAll('.next-tabs-tab, [role=tab], li')]
        .map(t => (t.textContent || '').replace(/\s+/g, '').trim().slice(0, 14))
        .filter(Boolean).slice(0, 12),
      text: text.slice(0, 500),
    });
    if (out.length >= 6) break;
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print(f'已连接 {target["id"][:8]}')
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.0)

    print(f'当前类目：{session.evaluate(CATEGORY_PATH)}')
    before = session.evaluate(DIALOGS) or []
    print(f'点击前可见弹层：{len(before)} 个')

    print('「修改类目」元素详情：' + json.dumps(
        session.evaluate(MODIFY_LINK_DETAIL), ensure_ascii=False))

    try:
        box = cdp.element_center(session, MODIFY_LINK)
    except cdp.CdpError as error:
        print(f'找不到「修改类目」：{error}')
        session.close()
        return 1
    print(f'「修改类目」位置：({box["x"]:.0f}, {box["y"]:.0f})')
    session.click(box['x'], box['y'])
    time.sleep(3)

    if not (session.evaluate(DIALOGS) or []):
        # 1688 上不少 <a> 绑的是 JS 处理器，真实鼠标点击不触发，要直接调 .click()
        print('真实点击无反应，回退 JS click')
        session.evaluate(
            "(() => { const el = [...document.querySelectorAll('a,span,button')]"
            ".filter(e => (e.textContent || '').trim() === '修改类目')[0];"
            " if (el) { el.click(); return true; } return false; })()")
        time.sleep(4)

    print(f'点击后地址：{session.evaluate("location.href")}')
    print('点击后的浏览器标签页：')
    for tab in cdp.list_targets(PORT):
        if tab.get('type') == 'page':
            print(f'  - {tab.get("title", "")[:30]:32} | {tab.get("url", "")[:95]}')

    dialogs = session.evaluate(DIALOGS) or []
    print(f'点击后可见弹层：{len(dialogs)} 个')
    print()
    for index, item in enumerate(dialogs, 1):
        print(f'--- 弹层 {index}：{item["w"]}x{item["h"]}  {item["cls"]!r}  '
              f'输入框 {item["inputs"]} 个')
        if item['tabs']:
            print(f'    页签/列表项：{" / ".join(item["tabs"])}')
        print(f'    文本：{item["text"][:380]}')
        print()

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

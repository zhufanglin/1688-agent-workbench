"""诊断：详情区的真实数据在哪一层，以及「高级编辑」会不会同步新插的图。

已知：插了 1 张图之后，`.description-editor` 的 DOM 变了（多了一块），
但 TinyMCE 的 `getContent()` 一点没变。两种解释：
  A. 平台的真数据是"快捷编辑"的模块列表，TinyMCE 只是打开抽屉时的快照
     → 那么切到「高级编辑」应该会把新图同步进去
  B. 图只进了渲染层，模型里没有 → 切过去也看不到

做法：先列出详情区的结构（找出"一屏一块"的准确选择器），再点「高级编辑」读一次 TinyMCE。
视图切换只是看点，不改内容；不保存。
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
DRAFT = '6aa66093e4b0b49e2e8873c4'
FORM_READY = ("!!([...document.querySelectorAll('input,textarea')]"
              ".find(el => (el.placeholder || '').includes('产品名称')))")

OUTLINE = r"""
(() => {
  const host = document.querySelector('.description-editor');
  if (!host) return { error: 'no .description-editor' };

  // 一级 / 二级子元素的类名与数量，用来找"一屏一块"的容器
  const outline = [];
  for (const child of host.children) {
    const entry = { cls: String(child.className || '').slice(0, 60),
                    children: child.children.length,
                    imgs: child.querySelectorAll('img').length };
    const first = child.children[0];
    if (first) {
      entry.firstChildCls = String(first.className || '').slice(0, 60);
      entry.firstChildCount = child.querySelectorAll(
        '.' + String(first.className || 'x').split(/\s+/)[0]).length;
    }
    outline.push(entry);
  }

  // tab 标签（批发/详情/推荐、高级编辑/快捷编辑）
  const tabs = [...host.querySelectorAll('[role=tab],[class*=tab]')]
    .map(t => (t.textContent || '').replace(/\s+/g, '').slice(0, 12))
    .filter(Boolean).slice(0, 14);

  // 整页范围内"高级编辑/快捷编辑"这两个入口
  const switches = [];
  for (const el of document.querySelectorAll('a,button,span,div,li')) {
    const text = (el.textContent || '').replace(/\s+/g, '');
    if (!['高级编辑', '快捷编辑'].includes(text)) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.width > 200) continue;
    switches.push({ text: text, tag: el.tagName.toLowerCase(),
                    cls: String(el.className || '').slice(0, 50),
                    x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) });
    if (switches.length >= 6) break;
  }

  const eds = (window.tinymce && window.tinymce.editors) || [];
  let html = '';
  try { html = eds[0] ? (eds[0].getContent() || '') : ''; } catch (e) { html = ''; }

  return {
    outline: outline,
    tabs: tabs,
    switches: switches,
    htmlLen: html.length,
    htmlImgs: (html.match(/<img\b/gi) || []).length,
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    _target, session = cdp.pick_healthy_page(PORT, f'draftId={DRAFT}', FORM_READY)
    session.auto_accept_dialogs()
    session.send('Page.bringToFront', timeout=8)
    time.sleep(1.0)

    print('=== 详情区结构 ===')
    state = session.evaluate(OUTLINE) or {}
    print(f"  TinyMCE：长度 {state.get('htmlLen')}，图 {state.get('htmlImgs')} 张")
    print(f"  页签：{state.get('tabs')}")
    print('  一级子元素：')
    for entry in (state.get('outline') or []):
        print(f"    .{entry.get('cls')!r:64} 子元素={entry.get('children')}"
              f" 图={entry.get('imgs')} 首个孙类名={entry.get('firstChildCls')!r}"
              f" 同类数量={entry.get('firstChildCount')}")

    print()
    print('  「高级编辑 / 快捷编辑」入口：')
    for item in (state.get('switches') or []):
        print(f"    {item['text']} <{item['tag']}> .{item['cls']!r} @({item['x']},{item['y']})")

    # 点「高级编辑」，看 TinyMCE 会不会被同步
    target = next((s for s in (state.get('switches') or []) if s['text'] == '高级编辑'), None)
    if not target:
        print()
        print('没找到「高级编辑」入口，跳过同步实验')
        session.close()
        return 0

    print()
    print('=== 点「高级编辑」，看 TinyMCE 会不会同步新图 ===')
    session.click(target['x'], target['y'])
    for step in range(8):
        time.sleep(2)
        after = session.evaluate(OUTLINE) or {}
        print(f"[{(step + 1) * 2:>2}s] TinyMCE 长度={after.get('htmlLen')}"
              f" 图={after.get('htmlImgs')}")
        if after.get('htmlImgs') and after.get('htmlImgs') != state.get('htmlImgs'):
            print('  → 同步了，图数变了')
            break

    print()
    print('=== 切回「快捷编辑」 ===')
    back = next((s for s in (state.get('switches') or []) if s['text'] == '快捷编辑'), None)
    if back:
        try:
            session.click(back['x'], back['y'])
            time.sleep(1.5)
            print('  已切回')
        except cdp.CdpError as error:
            print(f'  切回失败：{str(error)[:60]}')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

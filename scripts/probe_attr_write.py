"""侦察：类目属性的控件怎么"写入"。

已知：属性项是 `.decorate-cat-prop[cat-prop-id="<平台编号>"]`，
名称在 `.cat-prop-label`，当前值在 `.next-select-values em`。
但"能读"不等于"能写"—— 这些 Fusion 下拉/组合框的交互没验证过。

这个脚本在**当前草稿页**上把一个属性设成它的某个合法选项，然后读回：
  1. 列出所有属性（编号 / 名称 / 控件类型 / 当前值）
  2. 挑第一个有选项的下拉
  3. 点它 → 看浮层 → 点第 2 个选项 → 读回提交后的值

改的只是页面上未保存的表单值，不点保存、不点发布。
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
FORM_READY = ("!!([...document.querySelectorAll('input,textarea')]"
              ".find(el => (el.placeholder || '').includes('产品名称')))")

LIST_ATTRS = r"""
(() => {
  const out = [];
  for (const item of document.querySelectorAll('.decorate-cat-prop')) {
    const label = item.querySelector('.cat-prop-label');
    const picked = [...item.querySelectorAll('.next-select-values em')]
      .map(e => (e.textContent || '').trim()).filter(Boolean);
    const inputs = [...item.querySelectorAll('input')];
    const typed = inputs.map(i => (i.value || '').trim()).filter(Boolean);
    out.push({
      id: item.getAttribute('cat-prop-id'),
      name: label ? (label.textContent || '').replace(/\s+/g, '').slice(0, 20) : null,
      kind: item.querySelector('.next-select') ? '下拉' : (inputs.length ? '输入' : '无控件'),
      value: (picked.length ? picked : typed).join(' / ') || '（空）',
      inputCount: inputs.length,
    });
  }
  return out;
})()
"""

# 点开之后浮层里长什么样
OPEN_STATE = r"""
(() => {
  const pops = [...document.querySelectorAll('.next-overlay-wrapper, .next-menu, .next-select-menu')]
    .filter(el => { const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0; });
  const lists = [];
  for (const pop of pops) {
    const items = [...pop.querySelectorAll('li, .next-menu-item')].map(li => ({
      text: (li.textContent || '').replace(/\s+/g, '').slice(0, 20),
      cls: String(li.className || '').slice(0, 46),
      selected: /selected|active|current/i.test(String(li.className || '')),
      x: Math.round(li.getBoundingClientRect().x + li.getBoundingClientRect().width / 2),
      y: Math.round(li.getBoundingClientRect().y + li.getBoundingClientRect().height / 2),
    })).filter(i => i.text);
    if (items.length) lists.push({ cls: String(pop.className || '').slice(0, 50), items: items.slice(0, 12) });
  }
  return {
    overlayCount: pops.length,
    lists: lists,
    focused: (document.activeElement ? document.activeElement.tagName : null),
  };
})()
"""

INPUT_VALUE = r"""
(() => {
  const item = document.querySelector('.decorate-cat-prop[cat-prop-id="%s"]');
  if (!item) return { error: 'no prop' };
  const picked = [...item.querySelectorAll('.next-select-values em')]
    .map(e => (e.textContent || '').trim()).filter(Boolean);
  const typed = [...item.querySelectorAll('input')].map(i => (i.value || '').trim());
  return { picked: picked, typed: typed, text: (item.innerText || '').replace(/\s+/g, ' ').slice(0, 60) };
})()
"""

TEMLATE = None
# element_center 收的是 **JS 表达式**（会被包一层括号求值），不是选择器字符串。
CONTROL = (
    "document.querySelector('.decorate-cat-prop[cat-prop-id=\"%s\"] .next-select-values')"
    " || document.querySelector('.decorate-cat-prop[cat-prop-id=\"%s\"] .next-select')"
    " || document.querySelector('.decorate-cat-prop[cat-prop-id=\"%s\"] input')"
)


def press_arrow_down(session: cdp.CdpSession) -> None:
    for kind in ('rawKeyDown', 'keyUp'):
        session.send('Input.dispatchKeyEvent', {
            'type': kind, 'key': 'ArrowDown', 'code': 'ArrowDown',
            'windowsVirtualKeyCode': 40, 'nativeVirtualKeyCode': 40,
        })


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    _target, session = cdp.pick_healthy_page(PORT, 'publish.htm', FORM_READY)
    session.auto_accept_dialogs()
    session.send('Page.bringToFront', timeout=8)
    time.sleep(1.0)

    attrs = session.evaluate(LIST_ATTRS) or []
    print(f'=== 当前草稿的 {len(attrs)} 条属性 ===')
    for item in attrs:
        print(f"  {item['id']:>6}  {item['name'] or '?':<14} [{item['kind']}] "
              f"当前={item['value']!r}  输入框={item['inputCount']}")

    target = next((a for a in attrs if a['kind'] == '下拉'), None)
    if not target:
        print()
        print('没有下拉属性，换用第一个有控件的属性')
        target = next((a for a in attrs if a['inputCount']), None)
    if not target:
        print('页面上没有可写的属性控件')
        session.close()
        return 1

    print()
    print(f"=== 拿「{target['name']}」(id={target['id']}) 做写入实验 ===")
    finder = CONTROL % (target['id'], target['id'], target['id'])
    try:
        box = cdp.element_center(session, finder)
    except cdp.CdpError as error:
        print(f'  找不到控件：{error}')
        session.close()
        return 1
    print(f"  控件位置：({box['x']:.0f}, {box['y']:.0f})")
    session.click(box['x'], box['y'])
    time.sleep(1.2)

    state = session.evaluate(OPEN_STATE) or {}
    print(f"  点一下之后：浮层 {state.get('overlayCount')} 个，"
          f"列表 {len(state.get('lists') or [])} 个")
    if not (state.get('lists') or []):
        print('  浮层没出来，按一下 ↓ 试试')
        press_arrow_down(session)
        time.sleep(1.2)
        state = session.evaluate(OPEN_STATE) or {}
        print(f"  按 ↓ 之后：浮层 {state.get('overlayCount')} 个，"
              f"列表 {len(state.get('lists') or [])} 个")

    lists = state.get('lists') or []
    if not lists:
        print('  还是没读到选项，说明这套交互和预期不同，需要换思路')
        session.close()
        return 1

    options = lists[0]['items']
    print(f"  第一个列表（{lists[0]['cls']!r}）里的选项：")
    for opt in options[:8]:
        print(f"    {opt['text']!r} {opt['cls']!r} 选中={opt['selected']} @({opt['x']},{opt['y']})")

    # 挑一个"和当前值不同"的选项来点，这样能确认写入真的发生了
    current = target['value']
    pick = next((o for o in options if o['text'] and o['text'] != current), options[0])
    print()
    print(f"  尝试把值设成 {pick['text']!r}（当前是 {current!r}）")
    session.click(pick['x'], pick['y'])
    time.sleep(1.5)

    readback = session.evaluate(INPUT_VALUE % target['id']) or {}
    print(f"  读回：{json.dumps(readback, ensure_ascii=False)}")
    if pick['text'] in (readback.get('picked') or []) or pick['text'] in (readback.get('typed') or []):
        print('  → 写入成功，读回一致')
    else:
        print('  → 值没进去，需要换交互方式')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

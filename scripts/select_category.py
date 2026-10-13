"""在「选择商品类目」页点选一个类目（只选，不提交）。

类目是三级联动的 cascader：一级在左侧长列表（`li.next-menu-item`），
常用类目是顶部的快捷入口（`a.recommand-cat`）。点完之后要读「已选类目」
确认选中的层级，再决定是继续下钻还是可以确认。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
SELECTED = r"""
(() => {
  const text = (document.body.innerText || '').replace(/\s+/g, ' ');
  const hit = text.match(/已选类目：([^©]{0,140})/);
  return hit ? hit[1].trim() : '（读不到已选类目）';
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='点选商品类目')
    parser.add_argument('--text', required=True, help='要点击的类目文本，如 纸盒')
    parser.add_argument('--selector', default='a.recommand-cat',
                        help='候选元素选择器，默认常用类目')
    parser.add_argument('--confirm', action='store_true',
                        help='改为点击「确认类目」并报告跳转结果')
    args = parser.parse_args()

    target, session = cdp.pick_healthy_page(PORT, 'select.htm', '!!document.title', timeout=15)
    print(f'已连接 {target["id"][:8]}')
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.0)
    print(f'点击前 → {session.evaluate(SELECTED)}')

    if args.confirm:
        confirm_finder = (
            "[...document.querySelectorAll('button,a,span,div')]"
            ".filter(e => { const t = (e.textContent || '').trim();"
            " return t.indexOf('确认类目') >= 0 && t.length < 20; })"
            ".filter(e => { const r = e.getBoundingClientRect();"
            " return r.width > 0 && r.height > 0; })[0]")
        try:
            cbox = cdp.element_center(session, confirm_finder)
        except cdp.CdpError:
            print('找不到「确认类目」，候选如下：')
            candidates = session.evaluate(
                "[...document.querySelectorAll('button,a,span')]"
                ".filter(e => (e.textContent || '').indexOf('确认') >= 0)"
                ".slice(0, 12)"
                ".map(e => e.tagName + '.' + String(e.className || '').slice(0, 34)"
                " + '  |  ' + (e.textContent || '').trim().slice(0, 24))") or []
            for item in candidates:
                print('   ', item)
            session.close()
            return 1
        print(f'「确认类目」位置：({cbox["x"]:.0f}, {cbox["y"]:.0f})')
        session.click(cbox['x'], cbox['y'])
        time.sleep(6)
        print(f'跳转到：{session.evaluate("location.href")[:140]}')
        session.close()
        return 0

    finder = ("[...document.querySelectorAll(%s)]"
              ".filter(e => (e.textContent || '').trim() === %s)[0]"
              % (repr(args.selector), repr(args.text)))
    try:
        box = cdp.element_center(session, finder)
    except cdp.CdpError as error:
        print(f'没找到「{args.text}」：{error}')
        session.close()
        return 1
    print(f'「{args.text}」位置：({box["x"]:.0f}, {box["y"]:.0f})')
    session.click(box['x'], box['y'])
    time.sleep(3.5)

    print(f'点击后 → {session.evaluate(SELECTED)}')
    body = session.evaluate(
        "(document.body.innerText || '').replace(/\\s+/g, ' ').slice(0, 700)", timeout=20)
    print()
    print('页面当前内容：' + (body or ''))
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""验证执行器能自己打开草稿页（真机）。

背景：驱动原先是"只依附人工已经打开的页"，批量上架时每个商品都要人先手开一次页。
现在改成"优先复用已开的合规页，没有就自己开"。这个脚本专门验后半段。

同时核对三条不该被打破的约束：
  1. 执行器开的页只带 draftId，**地址里不能出现 operator=new**；
  2. 开出来的页确实是对应草稿（draft_id 一致）；
  3. 只新增自己的标签页，不去动别的页。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import CdpBrowserDriver  # noqa: E402

PORT = 9222
DRAFT_ID = '6aa66093e4b0b49e2e8873c4'


def page_tabs() -> list[dict]:
    return [t for t in cdp.list_targets(PORT) if t.get('type') == 'page']


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    before = page_tabs()
    print(f'开页前有 {len(before)} 个标签页：')
    for tab in before:
        print(f'  - {tab.get("title", "")[:30]:32} | {tab.get("url", "")[:88]}')
    print()

    driver = CdpBrowserDriver(PORT, DRAFT_ID)
    print('调用驱动的 _open_draft_tab()（强制走"自己开页"这条路）…')
    session = driver._open_draft_tab(DRAFT_ID)

    driver.session = session
    facts = driver.facts()
    url = str(facts.get('url') or '')

    after = page_tabs()
    print()
    print('=== 结果 ===')
    print(f'标签页：{len(before)} → {len(after)}（新增 {len(after) - len(before)}）')
    print(f'新页地址：{url[:120]}')
    print(f'草稿号：{facts.get("draft_id")}（期望 {DRAFT_ID}）')
    print(f'类目：{facts.get("category_name")}')
    print()
    checks = [
        ('地址不含 operator=new', 'operator=new' not in url),
        ('草稿号一致', facts.get('draft_id') == DRAFT_ID),
        ('只新增了一个标签页', len(after) - len(before) == 1),
        ('表单已渲染（标题输入框在）', bool(facts.get('has_save_draft'))),
    ]
    for label, ok in checks:
        print(f'  [{"OK" if ok else "!!"}] {label}')

    session.close()
    driver.close()
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""清理：关掉被搞挂的草稿标签页，把诊断时导航走的店铺页还回去。

那两个 publish 标签页是"孤儿对话框"的受害者 —— 渲染器永久阻塞，
连 `Page.navigate` 都不回话，只能关掉。它们本来就都是同一个测试草稿的重复副本，
关掉不影响任何东西。

店铺商品列表页是诊断脚本为了做对照实验导航到 about:blank 的，这里导航回去。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222
STORE_URL = 'https://ycyszp.1688.com/page/offerlist.htm'


def browser_session() -> cdp.CdpSession:
    with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/version', timeout=6) as resp:
        return cdp.CdpSession(json.load(resp)['webSocketDebuggerUrl'], timeout=10)


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    print('=== 清理前 ===')
    for tab in cdp.list_targets(PORT):
        if tab.get('type') == 'page':
            print(f"  {tab['id'][:8]}  {(tab.get('title') or '')[:24]!r}"
                  f"  {(tab.get('url') or '')[:64]}")

    browser = browser_session()
    for tab in cdp.list_targets(PORT):
        if tab.get('type') != 'page':
            continue
        url = tab.get('url') or ''
        tid = tab['id']

        # 1) 卡死的页：连导航都不回话，只能关掉。
        # 判据是"能不能回话"，不是 URL —— 挂掉的页 URL 可能已经变成 about:blank。
        session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=6)
        try:
            session.evaluate('1', timeout=5)
            session.close()
        except cdp.CdpError:
            session.close()
            browser.send('Target.closeTarget', {'targetId': tid}, timeout=10)
            print(f'  {tid[:8]} 已关闭（渲染器已挂，标题残留 {tab.get("title", "")[:16]!r}）')
            continue

        # 2) 诊断时被导航到 about:blank 的店铺页：还回去
        if url.startswith('about:blank') and tab.get('title', '') in ('about:blank', ''):
            session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=8)
            try:
                session.send('Page.navigate', {'url': STORE_URL}, timeout=10)
                print(f'  {tid[:8]} 已导航回店铺商品列表')
            except cdp.CdpError as error:
                print(f'  {tid[:8]} 导航回去失败：{str(error)[:50]}')
            finally:
                session.close()
    browser.close()

    time.sleep(3)
    print()
    print('=== 清理后 ===')
    for tab in cdp.list_targets(PORT):
        if tab.get('type') == 'page':
            print(f"  {tab['id'][:8]}  {(tab.get('title') or '')[:24]!r}"
                  f"  {(tab.get('url') or '')[:64]}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

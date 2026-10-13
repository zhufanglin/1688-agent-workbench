"""受控实验：`Page.reload` 会不会把 1688 草稿页搞挂？

背景：三个 publish.htm 标签页全部 `Runtime.evaluate` 超时，只能列出来、不能对话。
必须区分两种原因，因为处理方式完全相反：
  * 标签页历史累积出的坏状态（关掉重开就好）
  * **`Page.reload` 本身就会挂**（那执行器"每次写之前先重载"的设计就得改）

步骤：
  1. 先看哪些页卡住、哪些正常（拿标题当旁证，标题是浏览器进程侧的）
  2. 对卡住的页试 `Page.navigate about:blank`，能救回来说明只是页面级卡顿
  3. 关掉救不回来的 publish 标签页（全是同一个草稿的重复副本，本来已经不能用）
  4. 开一个全新标签页 → 确认能对话 → 发 `Page.reload` → 连续观察 60 秒

这个脚本不点页面里的任何按钮，除了步骤 3 的关标签页。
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
DRAFT = '6aa66093e4b0b49e2e8873c4'
DRAFT_URL = f'https://offer-new.1688.com/popular/publish.htm?draftId={DRAFT}'
FORM_READY = ("!!([...document.querySelectorAll('input,textarea')]"
              ".find(el => (el.placeholder || '').includes('产品名称')))")
STATE = ("({ready: document.readyState, url: location.href.slice(0, 70),"
         " titleInput: !![...document.querySelectorAll('input,textarea')]"
         ".find(el => (el.placeholder || '').includes('产品名称'))})")


def targets() -> list[dict]:
    return [t for t in cdp.list_targets(PORT) if t.get('type') == 'page']


def probe(tab: dict) -> tuple[bool, str]:
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=6)
    try:
        session.send('Runtime.enable', timeout=6)
        value = session.evaluate(STATE, timeout=6)
        return True, json.dumps(value, ensure_ascii=False)
    except cdp.CdpError as error:
        return False, str(error)[:60]
    finally:
        session.close()


def close_target(target_id: str) -> None:
    """用浏览器级会话关标签页 —— 渲染器挂了也能关。"""
    with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/version', timeout=6) as resp:
        browser_ws = json.load(resp)['webSocketDebuggerUrl']
    session = cdp.CdpSession(browser_ws, timeout=10)
    try:
        session.send('Target.closeTarget', {'targetId': target_id}, timeout=10)
    finally:
        session.close()


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    print('=== 1. 当前标签页 ===')
    stuck, healthy = [], []
    for tab in targets():
        ok, detail = probe(tab)
        kind = '正常' if ok else '卡住'
        print(f"  [{kind}] {tab['id'][:8]} 标题={tab.get('title', '')[:22]!r} "
              f"url={(tab.get('url') or '')[:64]}")
        (healthy if ok else stuck).append(tab)

    print()
    print('=== 2. 对卡住的页试导航到 about:blank ===')
    for tab in stuck:
        session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=6)
        try:
            session.send('Page.navigate', {'url': 'about:blank'}, timeout=8)
            time.sleep(2)
            ok, detail = probe(tab)
            print(f"  {tab['id'][:8]} 导航后{'活了：' + detail if ok else '仍卡住'}")
            if ok:
                healthy.append(tab)
        except cdp.CdpError as error:
            print(f"  {tab['id'][:8]} 导航也超时：{str(error)[:50]}")
        finally:
            session.close()

    print()
    print('=== 3. 关掉仍然卡住的 publish 标签页 ===')
    for tab in targets():
        if 'publish.htm' not in (tab.get('url') or ''):
            continue
        if tab['id'] in {t['id'] for t in healthy}:
            continue
        try:
            close_target(tab['id'])
            print(f"  已关闭 {tab['id'][:8]}")
        except Exception as error:  # noqa: BLE001
            print(f"  关闭 {tab['id'][:8]} 失败：{str(error)[:60]}")
    time.sleep(2)

    print()
    print('=== 4. 开一个全新标签页，先确认能对话 ===')
    tab = cdp.open_tab(PORT, DRAFT_URL)
    print(f"  新标签页 {tab.get('id', '')[:8]}")
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=15)
    ready = False
    deadline = time.time() + 75
    while time.time() < deadline:
        try:
            if session.evaluate(FORM_READY, timeout=8):
                ready = True
                break
        except cdp.CdpError:
            pass
        time.sleep(1.0)
    print(f"  表单就绪：{ready}")

    if not ready:
        print('  新开的页都渲染不出表单，先不继续')
        session.close()
        return 1

    print()
    print('=== 5. 发 Page.reload，观察 60 秒 ===')
    session.send('Page.enable')
    session.send('Page.reload', {'ignoreCache': False})
    survived = True
    for step in range(12):
        time.sleep(5)
        try:
            value = session.evaluate(STATE, timeout=6)
            print(f'  [{(step + 1) * 5:>3}s] {json.dumps(value, ensure_ascii=False)}')
            if value and value.get('titleInput'):
                print('  → 重载后表单回来了')
                break
        except cdp.CdpError as error:
            print(f'  [{(step + 1) * 5:>3}s] 读取超时：{str(error)[:50]}')

    try:
        session.evaluate(STATE, timeout=6)
        print()
        print('结论：重载之后页面还能对话 —— 之前那三个是标签页自身的坏状态')
    except cdp.CdpError:
        survived = False
        print()
        print('结论：重载之后页面就卡住了 —— 这不是标签页的问题，是重载本身')

    session.close()
    return 0 if survived else 1


if __name__ == '__main__':
    raise SystemExit(main())

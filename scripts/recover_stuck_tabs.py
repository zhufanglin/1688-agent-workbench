"""恢复被原生对话框卡住的草稿页。

症状：`Runtime.evaluate` 一律超时，但调试端口本身好好的、标签页也列得出来。
原因通常是页面弹了原生 confirm/alert（重载有未保存改动的草稿页时就会弹），
渲染器主线程被阻塞 —— `Page.handleJavaScriptDialog` 在浏览器进程侧处理，
所以即使渲染器卡住也能回话。

这个脚本只做一件事：给每个 publish.htm 标签页回一句"确认"，看它能不能活过来。
不点任何页面按钮、不改任何内容。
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
PROBE = "({ready: document.readyState, title: document.title.slice(0, 30)})"


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    tabs = [t for t in cdp.list_targets(PORT)
            if t.get('type') == 'page' and 'publish.htm' in (t.get('url') or '')]
    print(f'publish.htm 标签页：{len(tabs)} 个')
    print()

    for tab in tabs:
        label = tab['id'][:8]
        session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=8)
        # 先确认它是不是真卡住
        try:
            before = session.evaluate(PROBE, timeout=6)
            print(f'{label}  本来就正常：{json.dumps(before, ensure_ascii=False)}')
            session.close()
            continue
        except cdp.CdpError as error:
            print(f'{label}  卡住：{str(error)[:60]}')

        # 先回话，再谈别的：`Page.handleJavaScriptDialog` 是在浏览器进程侧处理的，
        # 渲染器被对话框阻塞时它照样能回。反过来 `Page.enable` 要进渲染器，会超时 ——
        # 所以不能拿它当"能不能回话"的前置条件。
        answered = 0
        for attempt in range(5):
            try:
                session.send('Page.handleJavaScriptDialog', {'accept': True}, timeout=6)
                answered += 1
                print(f'         第 {attempt + 1} 次回话成功')
                time.sleep(1.0)
            except cdp.CdpError as error:
                print(f'         第 {attempt + 1} 次回话：{str(error)[:70]}')
                break

        try:
            after = session.evaluate(PROBE, timeout=8)
            print(f'         → 恢复了：{json.dumps(after, ensure_ascii=False)}'
                  f'（回了 {answered} 次话）')
        except cdp.CdpError as error:
            print(f'         → 仍然卡住：{str(error)[:60]}')
        session.close()
        print()

    return 0


if __name__ == '__main__':
    raise SystemExit(main())

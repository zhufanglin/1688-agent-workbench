"""诊断：重载之后页面到底渲染成什么样（就绪判据为什么不过）。

不写任何东西，只看。跑完不做任何改动。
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

STATE = """
(() => {
  const title = [...document.querySelectorAll('input,textarea')]
    .find(el => (el.placeholder || '').includes('产品名称'));
  const slots = [...document.querySelectorAll('.module-picture-cover-wrapper')];
  return {
    ready: document.readyState,
    url: location.href.slice(0, 110),
    titleInput: !!title,
    titlePlaceholder: title ? title.placeholder : null,
    slotCount: slots.length,
    firstSlotHasImg: slots.length ? !!slots[0].querySelector('img') : null,
    firstSlotText: slots.length ? (slots[0].innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 40) : null,
    saveDraft: !!document.getElementById('saveDraftButton'),
    body: (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ').slice(0, 260),
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    tabs = [t for t in cdp.list_targets(PORT)
            if t.get('type') == 'page' and 'publish.htm' in (t.get('url') or '')]
    print(f'含 publish.htm 的标签页：{len(tabs)} 个')
    for t in tabs:
        print('  ', t['id'][:8], '| draftId 匹配:', DRAFT in (t.get('url') or ''),
              '|', (t.get('url') or '')[:100])

    target, session = cdp.pick_healthy_page(PORT, f'draftId={DRAFT}', FORM_READY)
    print()
    print(f'选中的标签页：{target["id"][:8]}')
    print(json.dumps(session.evaluate(STATE), ensure_ascii=False, indent=2))

    print()
    print('→ 发 Page.reload，然后每 5 秒看一次')
    session.send('Page.enable')
    session.send('Page.reload', {'ignoreCache': False})
    for step in range(12):
        time.sleep(5)
        try:
            state = session.evaluate(STATE, timeout=6) or {}
        except cdp.CdpError as error:
            print(f'[{(step + 1) * 5:>3}s] 读取失败（加载中）：{str(error)[:60]}')
            continue
        print(f'[{(step + 1) * 5:>3}s] ready={state.get("ready")} '
              f'titleInput={state.get("titleInput")} slots={state.get("slotCount")} '
              f'首槽有图={state.get("firstSlotHasImg")} 首槽文本={state.get("firstSlotText")!r}')
        if step == 1:
            print(f'       正文：{state.get("body")}')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

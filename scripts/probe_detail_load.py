"""诊断：重载之后，详情区的内容到底什么时候才算"真的到位"。

上一轮真机验证踩到的坑：重载完读到的详情区是"空的"（TinyMCE `getContent()` 返回空串），
于是 keep 模式判定"没有内容"就插了图；过一会儿内容才异步加载进来，
数字变成 10 张 —— 基线和结果都是在错误的时刻读的。

所以需要一条"详情区已加载完成"的页面判据。这个脚本只观察，不写任何东西：
连接草稿页 → 重载 → 每 2 秒把各种可能的判据打一遍，看哪个最先稳定下来。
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

TIMELINE = r"""
(() => {
  const eds = (window.tinymce && window.tinymce.editors) || [];
  const ed = eds[0] || null;
  let initialized = null, html = '';
  if (ed) {
    try { initialized = !!ed.initialized; } catch (e) { initialized = 'err'; }
    try { html = ed.getContent() || ''; } catch (e) { html = 'ERR'; }
  }
  const host = document.querySelector('.description-editor');
  // 详情区里各种可能"已经渲染出来"的痕迹
  const marks = {};
  if (host) {
    marks.hostTextLen = (host.innerText || '').replace(/\s+/g, '').length;
    marks.hostImgs = host.querySelectorAll('img').length;
    marks.hostChildren = host.children.length;
    marks.quickGridItems = host.querySelectorAll('[class*=item],[class*=module],[class*=card]').length;
  }
  // 网络层：详情内容大概是异步拉的
  const resources = performance.getEntriesByType('resource')
    .map(r => (r.name || '').split('?')[0])
    .filter(n => /detail|description|draft|offer/i.test(n))
    .map(n => n.slice(-58)).slice(-6);
  return {
    ready: document.readyState,
    editorCount: eds.length,
    initialized: initialized,
    htmlLen: html.length,
    imgCount: (html.match(/<img\b/gi) || []).length,
    hostFound: !!host,
    marks: marks,
    resources: resources,
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, f'draftId={DRAFT}', FORM_READY)
    print(f'已连接 {target["id"][:8]}')
    session.auto_accept_dialogs()

    print()
    print('=== 重载前 ===')
    before = session.evaluate(TIMELINE) or {}
    print(f'  {json.dumps(before, ensure_ascii=False)}')

    print()
    print('=== 发 Page.reload ===')
    session.send('Page.reload', {'ignoreCache': False})

    previous = None
    for step in range(30):
        time.sleep(2)
        try:
            state = session.evaluate(TIMELINE, timeout=8) or {}
        except cdp.CdpError as error:
            print(f'[{(step + 1) * 2:>3}s] 读取超时（加载中）')
            continue
        line = (f'[{(step + 1) * 2:>3}s] ready={state.get("ready"):>11}'
                f' 实例={state.get("editorCount")} init={state.get("initialized")}'
                f' HTML={state.get("htmlLen"):>5} 图={state.get("imgCount")}')
        changed = ''
        if previous is not None:
            if state.get('htmlLen') != previous.get('htmlLen'):
                changed += ' ←HTML变了'
            if state.get('imgCount') != previous.get('imgCount'):
                changed += ' ←图数变了'
        print(line + changed)
        if step in (0, 3, 8):
            print(f'        痕迹：{json.dumps(state.get("marks"), ensure_ascii=False)}')
            print(f'        相关请求：{state.get("resources")}')
        previous = state
        if state.get('imgCount'):
            print()
            print(f'→ 第 {(step + 1) * 2} 秒详情区有 {state.get("imgCount")} 张图，内容到位')
            break

    print()
    print('=== 从"重载前"到到位的间隔就是 keep 判据要等的时长 ===')
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

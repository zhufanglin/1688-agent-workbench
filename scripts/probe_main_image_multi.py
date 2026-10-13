"""侦察：主图弹层能不能一次推多张（只读，不推文件）。

背景：文件夹里一套主图是 5 张，而执行器现在只会传第一张。
要支持 5 张，先得知道：
  1. 主图有几个槽位、现在填了几个
  2. 「添加图片」打开的弹层里，推文件入口是否 `multiple`
  3. 弹层里的上限/计数文案是什么（详情页是「要插入的图片(N/40)」，主图应该不同）

只点「添加图片」把弹层打开看一眼，**不推文件、不点提交**，然后关掉。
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
PICMAN = 'picman.1688.com'
# 「添加图片」只出现在**空的主图槽**里。槽 0 已填时它是没有这个按钮的，
# 所以不能写死 `.module-picture-cover-wrapper[0]`（踩过一次：报"未找到页面元素"）。
# 另外：.module-picture-cover-wrapper 一共 12 个，**只有前 5 个是主图槽**，
# 6 号之后是主图视频 / 商品讲解视频 / 选型视频。
ADD_IMAGE_SPAN = ("[...document.querySelectorAll('.module-picture-cover-wrapper')]"
                  ".map(slot => [...slot.querySelectorAll('span')]"
                  ".find(el => el.textContent.trim() === '添加图片'))"
                  ".find(Boolean)")

SLOTS = r"""
(() => {
  const slots = [...document.querySelectorAll('.module-picture-cover-wrapper')];
  return {
    count: slots.length,
    filled: slots.filter(s => s.querySelector('img')).length,
    text: slots.map(s => (s.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 16)),
  };
})()
"""

FRAME_STATE = r"""
(() => {
  const text = (document.body.innerText || '').replace(/\s+/g, ' ');
  const input = document.querySelector('.uploader input[type=file]')
             || document.querySelector('input[type=file]');
  const counters = text.match(/[^ ]{0,4}图片\s*[（(]\s*\d+\s*\/\s*\d+\s*[）)]/g) || [];
  return {
    url: location.href.slice(0, 150),
    scene: (location.href.match(/sceneType=(\w+)/) || [])[1] || null,
    hasUploader: !!document.querySelector('.uploader'),
    inputAccept: input ? (input.accept || '') : null,
    inputMultiple: input ? !!input.multiple : null,
    counters: counters,
    limitHint: (text.match(/您可以上传\d+张图片[^。]{0,40}/) || [])[0] || null,
    tabs: [...document.querySelectorAll('li')]
      .map(li => (li.textContent || '').replace(/\s+/g, '')).filter(Boolean).slice(0, 8),
    actions: [...document.querySelectorAll('a.button')]
      .map(a => (a.textContent || '').replace(/\s+/g, '').slice(0, 12)).filter(Boolean),
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    _target, session = cdp.pick_healthy_page(PORT, 'publish.htm', FORM_READY)
    session.auto_accept_dialogs()
    session.send('Page.bringToFront', timeout=8)
    time.sleep(1.0)

    slots = session.evaluate(SLOTS) or {}
    print('=== 主图槽位 ===')
    print(f"  槽位数：{slots.get('count')}，已填：{slots.get('filled')}")
    for index, text in enumerate(slots.get('text') or []):
        print(f"    槽 {index + 1}: {text!r}")

    print()
    print('=== 打开「添加图片」弹层（不推文件）===')
    try:
        box = cdp.element_center(session, ADD_IMAGE_SPAN)
        session.click(box['x'], box['y'])
    except cdp.CdpError as error:
        print(f'  点不到「添加图片」：{error}')
        session.close()
        return 1
    time.sleep(4)

    frame = session.wait_for_frame(PICMAN, timeout=20)
    if not frame:
        print('  弹层没开起来')
        session.close()
        return 1
    print(f'  picman 帧：{frame[:8]}')

    state = {}
    deadline = time.time() + 25
    while time.time() < deadline:
        context = session.isolated_context(frame, 'main-image-probe')
        state = session.evaluate(FRAME_STATE, context_id=context) or {}
        if state.get('hasUploader'):
            break
        time.sleep(1.0)
    print(json.dumps(state, ensure_ascii=False, indent=2))

    print()
    print('=== 判断 ===')
    print(f"  sceneType：{state.get('scene')}（主图那个）")
    print(f"  一次能推多张：{'是' if state.get('inputMultiple') else '否'}")
    print(f"  上限文案：{state.get('counters') or state.get('limitHint')}")

    print()
    print('=== 关掉弹层（未推文件、未提交）===')
    try:
        closer = ("(() => { const el = [...document.querySelectorAll('a,button,span,i,em')]"
                  ".filter(e => (e.textContent || '').trim() === '关闭')"
                  ".filter(e => { const r = e.getBoundingClientRect();"
                  " return r.width > 0 && r.height > 0 && r.width < 90; })[0];"
                  " if (!el) return false; el.click(); return true; })()")
        clicked = session.evaluate(closer)
        time.sleep(1.5)
        still = session.wait_for_frame(PICMAN, timeout=4)
        print('  弹层已关闭' if not still else f'  弹层可能还在（点了关闭={clicked}），请手工点掉')
    except cdp.CdpError as error:
        print(f'  关闭失败：{error}')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

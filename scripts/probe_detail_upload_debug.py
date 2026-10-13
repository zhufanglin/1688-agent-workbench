"""诊断：为什么推文件之后上传不启动（全卡在"准备上传"）。

之前单独探针（verify_detail_image_upload.py）里推进去 2 秒就传完了，
现在走执行器却不启动。要区分三种可能：
  1. CDP 的 set_file_input 没生效（input.files 还是 0）
  2. files 进去了，但应用没收到 change 事件
  3. 应用收到了、也排队了，但在等某个我们没触发的动作

**不点插入图片、不保存。**
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import (  # noqa: E402
    DETAIL_CLOSE_BUTTON,
    DETAIL_INSERT_BUTTON,
    DETAIL_PICMAN,
    DETAIL_SCENE,
    DETAIL_PICKER_PROGRESS,
)

PORT = 9222
READY_PROBE = ("!!([...document.querySelectorAll('input,textarea')]"
               ".find(el => (el.placeholder || '').includes('产品名称')))")
FOLDER = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
          r"\彩盒类图片\彩盒详情页（使用时需更换产品信息处对应主图）\images")

# 帧内实况：文件输入拿到了几个文件、队列长什么样、有没有别的提示
FRAME_DEBUG = r"""
(() => {
  const input = document.querySelector('.uploader input[type=file]')
             || document.querySelector('input[type=file]');
  const queue = document.querySelector('.uploader');
  const text = (document.body.innerText || '').replace(/\s+/g, ' ');
  const counter = text.match(/要插入的图片\s*[（(]\s*(\d+)\s*\/\s*(\d+)\s*[）)]/);
  return {
    inputFound: !!input,
    inputFiles: input ? input.files.length : -1,
    inputAccept: input ? (input.accept || '') : null,
    inputMultiple: input ? !!input.multiple : null,
    inputVisible: input ? (() => { const r = input.getBoundingClientRect();
                                   return r.width > 0 && r.height > 0; })() : null,
    selected: counter ? Number(counter[1]) : null,
    uploading: (text.match(/正在上传/g) || []).length,
    queued: (text.match(/准备上传/g) || []).length,
    // 队列面板那一段原文
    queueText: (() => {
      const hit = [...document.querySelectorAll('*')].find(
        el => el.children.length === 0 && /准备上传|正在上传/.test(el.textContent || ''));
      if (!hit) return null;
      let box = hit;
      for (let i = 0; i < 5 && box.parentElement; i++) box = box.parentElement;
      return (box.innerText || '').replace(/\s+/g, ' ').slice(0, 300);
    })(),
    tail: text.slice(-300),
  };
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(FOLDER)
    images = sorted(p for p in folder.iterdir() if p.suffix.lower() == '.jpg')[:3]

    _target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.2)

    box = cdp.element_center(session, DETAIL_INSERT_BUTTON)
    try:
        session.click(box['x'], box['y'])
    except cdp.CdpError:
        session.evaluate(f"(() => {{ const b = {DETAIL_INSERT_BUTTON}; if (b) b.click(); }})()")
    time.sleep(4)

    frame = session.wait_for_frame(DETAIL_SCENE, timeout=20)
    print(f'详情页帧（hexwork）：{str(frame)[:8]}')
    if not frame:
        session.close()
        return 1

    context = None
    deadline = time.time() + 30
    while time.time() < deadline:
        context = session.isolated_context(frame, 'detail-debug')
        if session.evaluate("!!document.querySelector('.uploader')", context_id=context):
            break
        time.sleep(1.0)

    session.evaluate("(() => { const t = document.querySelector('li.tab-upload');"
                     " if (t) t.click(); })()", context_id=context)
    time.sleep(1.5)

    before = session.evaluate(FRAME_DEBUG, context_id=context) or {}
    print(f"推文件前：inputFound={before.get('inputFound')} files={before.get('inputFiles')}"
          f" multiple={before.get('inputMultiple')} visible={before.get('inputVisible')}"
          f" accept={before.get('inputAccept')!r}")

    handle = cdp.element_handle(
        session, "document.querySelector('.uploader input[type=file]')", context_id=context)
    print(f'DOM.setFileInputFiles → {[p.name for p in images]}')
    session.send('DOM.enable')
    session.set_file_input(handle, [str(p) for p in images])

    print()
    print('--- 推文件后每 3 秒看一次 ---')
    for step in range(20):
        time.sleep(3)
        state = session.evaluate(FRAME_DEBUG, context_id=context) or {}
        progress = session.evaluate(DETAIL_PICKER_PROGRESS, context_id=context) or {}
        print(f'[{(step + 1) * 3:>3}s] files={state.get("inputFiles")}'
              f' 已选={state.get("selected")} 上传中={state.get("uploading")}'
              f' 排队={state.get("queued")} tips={progress.get("tips")}')
        if step == 0:
            print(f'       队列面板：{state.get("queueText")}')
            print(f'       正文尾部：{state.get("tail")}')
        if state.get('selected'):
            break

    print()
    print('--- 收尾 ---')
    try:
        session.evaluate(DETAIL_CLOSE_BUTTON)
        time.sleep(1.5)
        print('弹层已关闭' if not session.wait_for_frame(DETAIL_PICMAN, timeout=4)
              else '弹层可能还在，请手工点掉')
    except cdp.CdpError as error:
        print(f'关闭失败：{error}')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

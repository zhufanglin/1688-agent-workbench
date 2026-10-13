"""第四阶段：进详情页的 picman 弹层里看结构（只读，不推文件）。

第三阶段已经确认：详情页「插图片」弹出来的就是主图用的同一个 picman 选择器，
只是 URL 参数不同（`sceneType=hexwork`）。

这阶段的目的是核对"能不能直接复用主图那套上传三步"：
  1. 有没有 `li.tab-upload`（我的电脑）页签
  2. 有没有 `.uploader input[type=file]`（推文件的入口）
  3. 有没有 `a.button.submit`（插入图片）
  4. 弹层当前是什么相册、已有多少图

确认完就关掉弹层，把页面还原 —— 不推文件、不提交、不保存。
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
READY_PROBE = "document.readyState === 'complete' && !!document.querySelector('#saveDraftButton')"
PICMAN = 'picman.1688.com'

FRAME_PROBE = r"""
(() => {
  const out = {};
  out.url = location.href.slice(0, 160);
  out.readyState = document.readyState;
  out.hasUploader = !!document.querySelector('.uploader');
  out.tabs = [...document.querySelectorAll('li')]
    .map(li => (li.textContent || '').replace(/\s+/g, '').slice(0, 18))
    .filter(Boolean).slice(0, 24);
  out.fileInputs = [...document.querySelectorAll('input[type=file]')].map(i => ({
    cls: String(i.className || '').slice(0, 60),
    accept: i.accept || '',
    multiple: !!i.multiple,
    parentCls: String((i.parentElement && i.parentElement.className) || '').slice(0, 60),
  }));
  out.actions = [...document.querySelectorAll('a,button')]
    .map(b => (b.textContent || '').replace(/\s+/g, '').slice(0, 20))
    .filter(Boolean).slice(0, 20);
  out.album = (document.body.innerText.match(/当前相册[：:]\s*(\S+)/) || [])[1] || null;
  out.existing = [...document.querySelectorAll('img')]
    .filter(i => /alicdn|cbu01/.test(i.src || '')).length;
  out.bodyText = (document.body.innerText || '').replace(/\s+/g, ' ').slice(0, 300);
  return out;
})()
"""

CLOSE_BUTTON = ("[...document.querySelectorAll('a,button,span,i')]"
                ".filter(e => (e.textContent || '').trim() === '关闭'"
                " && e.offsetParent !== null)[0]")


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print(f'已连接 {target["id"][:8]}')

    frame = session.wait_for_frame(PICMAN, timeout=12)
    if not frame:
        print('没找到 picman 帧 —— 弹层可能已经关掉了')
        session.close()
        return 1
    print(f'picman 帧：{frame[:8]}')

    # 帧内可能还在渲染，等 .uploader 或 input 出现
    deadline = time.time() + 20
    info = {}
    while time.time() < deadline:
        context = session.isolated_context(frame, 'detail-picker-probe')
        info = session.evaluate(FRAME_PROBE, context_id=context, timeout=15) or {}
        if info.get('hasUploader') or info.get('fileInputs'):
            break
        time.sleep(1.0)

    print()
    print('=== picman 帧内结构 ===')
    print(json.dumps(info, ensure_ascii=False, indent=2))

    print()
    print('=== 对照主图上传三步 ===')
    tabs = info.get('tabs') or []
    actions = info.get('actions') or []
    checks = [
        ('① 我的电脑页签 li.tab-upload', '我的电脑' in ''.join(tabs)),
        ('② 推文件入口 .uploader input[type=file]', bool(info.get('fileInputs'))),
        ('③ 插入图片提交 a.button.submit', any('插入' in a for a in actions)),
    ]
    for label, ok in checks:
        print(f'  [{"OK" if ok else "缺"}] {label}')

    # 还原：关掉弹层
    print()
    try:
        box = cdp.element_center(session, CLOSE_BUTTON)
        session.click(box['x'], box['y'])
        time.sleep(1.5)
        still = session.wait_for_frame(PICMAN, timeout=4)
        print('弹层已关闭' if not still else '弹层可能还在，请手工确认')
    except cdp.CdpError as error:
        print(f'自动关闭弹层失败（{error}），请手工点掉')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

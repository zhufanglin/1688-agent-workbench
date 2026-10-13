"""诊断：点了「插入图片」之后，图到底进没进详情区、进了哪一层。

现象：弹层关掉了（平台接受了这次插入），但 TinyMCE 的 `getContent()` 图数没变。
要区分几种可能：
  1. 图进了"快捷编辑"的模块列表，而 TinyMCE 那份 HTML 只在切到「高级编辑」时才同步
  2. 插入被丢掉了（编辑器不在可编辑状态，回调写了个空）
  3. 图进了，但内容要过一会儿才刷新

做法：插入前后各读一遍详情区的**多种**信号，并各截一张详情区的图，肉眼对照。
只推 1 张图，且不保存。
"""

from __future__ import annotations

import base64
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
    DETAIL_PICKER_PROGRESS,
    DETAIL_SCENE,
    DETAIL_UPLOADER_READY,
)

PORT = 9222
DRAFT = '6aa66093e4b0b49e2e8873c4'
FORM_READY = ("!!([...document.querySelectorAll('input,textarea')]"
              ".find(el => (el.placeholder || '').includes('产品名称')))")
FOLDER = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
          r"\彩盒类图片\彩盒详情页（使用时需更换产品信息处对应主图）\images")

SURVEY = r"""
(() => {
  const eds = (window.tinymce && window.tinymce.editors) || [];
  const ed = eds[0] || null;
  let html = '';
  try { html = ed ? (ed.getContent() || '') : ''; } catch (e) { html = ''; }
  const host = document.querySelector('.description-editor');

  // 详情区里所有"带图"的痕迹，各种渲染方式都算上
  let cdnImgs = 0, anyImgs = 0, bgs = 0, rect = null, hostHtmlLen = 0;
  if (host) {
    for (const img of host.querySelectorAll('img')) {
      anyImgs += 1;
      if (/alicdn|cbu01/.test(img.src || '')) cdnImgs += 1;
    }
    for (const el of host.querySelectorAll('*')) {
      const bg = getComputedStyle(el).backgroundImage || '';
      if (/alicdn|cbu01/.test(bg)) bgs += 1;
    }
    hostHtmlLen = host.outerHTML.length;
    const r = host.getBoundingClientRect();
    rect = { x: Math.round(r.x), y: Math.round(r.y),
             w: Math.round(r.width), h: Math.round(r.height) };
  }

  // 详情区里的子块（快捷编辑的格子 / 装修模块）
  const blocks = host
    ? host.querySelectorAll('[class*=component],[class*=module],[class*=block],[class*=item]').length
    : 0;

  return {
    editorCount: eds.length,
    editorMode: ed && ed.mode ? ed.mode.get() : null,
    editorReadonly: ed ? (ed.getParam ? !!ed.getParam('readonly') : null) : null,
    htmlLen: html.length,
    htmlImgs: (html.match(/<img\b/gi) || []).length,
    htmlTail: html.slice(-160),
    hostFound: !!host,
    hostHtmlLen: hostHtmlLen,
    hostCdnImgs: cdnImgs,
    hostAnyImgs: anyImgs,
    hostBgImages: bgs,
    hostBlockCount: blocks,
    hostRect: rect,
    hostTextLen: host ? (host.innerText || '').replace(/\s+/g, '').length : 0,
  };
})()
"""


def clip_shot(session: cdp.CdpSession, rect: dict, target: Path, label: str) -> None:
    """只截详情区那一块，免得整页截图里什么都看不清。"""
    if not rect:
        print(f'  {label}：拿不到详情区位置，跳过截图')
        return
    try:
        session.send('Page.bringToFront', timeout=6)
        time.sleep(0.5)
        result = session.send('Page.captureScreenshot', {
            'format': 'png',
            'clip': {'x': rect['x'], 'y': rect['y'], 'width': rect['w'],
                     'height': rect['h'], 'scale': 1},
            'captureBeyondViewport': True,
        }, timeout=25)
        target.write_bytes(base64.b64decode(result['data']))
        print(f'  {label}：已截图 {target.name}（{rect["w"]}x{rect["h"]}）')
    except (cdp.CdpError, KeyError) as error:
        print(f'  {label}：截图失败 {str(error)[:70]}')


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    images = sorted(p for p in Path(FOLDER).iterdir() if p.suffix.lower() == '.jpg')[:1]
    print(f'将推入 1 张：{images[0].name}')

    _target, session = cdp.pick_healthy_page(PORT, f'draftId={DRAFT}', FORM_READY)
    session.auto_accept_dialogs()
    session.send('Page.bringToFront', timeout=8)
    time.sleep(1.0)

    print()
    print('=== 插入前 ===')
    before = session.evaluate(SURVEY) or {}
    print(json.dumps({k: v for k, v in before.items() if k != 'htmlTail'},
                     ensure_ascii=False, indent=2))
    print(f'  HTML 尾部：...{before.get("htmlTail")}')
    clip_shot(session, before.get('hostRect'),
              PROJECT_ROOT / 'artifacts' / 'detail-before-insert.png', '插入前')

    # 开弹层、推 1 张、等选中
    box = cdp.element_center(session, DETAIL_INSERT_BUTTON)
    try:
        session.click(box['x'], box['y'])
    except cdp.CdpError:
        session.evaluate(f"(() => {{ const b = {DETAIL_INSERT_BUTTON}; if (b) b.click(); }})()")
    time.sleep(4)

    frame = session.wait_for_frame(DETAIL_SCENE, timeout=20)
    if not frame:
        print('详情页弹层没开起来')
        session.close()
        return 1
    context = None
    deadline = time.time() + 30
    while time.time() < deadline:
        context = session.isolated_context(frame, 'detail-effect')
        if session.evaluate("!!document.querySelector('.uploader')", context_id=context):
            break
        time.sleep(1.0)
    session.evaluate("(() => { const t = document.querySelector('li.tab-upload');"
                     " if (t) t.click(); })()", context_id=context)

    ready_deadline = time.time() + 15
    while time.time() < ready_deadline:
        if session.evaluate(DETAIL_UPLOADER_READY, context_id=context):
            break
        time.sleep(0.5)

    handle = cdp.element_handle(
        session, "document.querySelector('.uploader input[type=file]')", context_id=context)
    session.send('DOM.enable')
    session.set_file_input(handle, [str(images[0])])
    print()
    print('已推入 1 张，等平台选中…')
    for _ in range(20):
        time.sleep(2)
        progress = session.evaluate(DETAIL_PICKER_PROGRESS, context_id=context) or {}
        if int(progress.get('selected') or 0) >= 1:
            print(f"  已选中 {progress.get('selected')}（tips={progress.get('tips')}）")
            break
    else:
        print('  等不到选中，中止')

    # 点插入
    session.evaluate("(() => { const b = document.querySelector('a.button.submit');"
                     " if (b) b.click(); })()", context_id=context)
    print('已点「插入图片」，等弹层关闭…')
    for _ in range(45):
        time.sleep(2)
        if not session.wait_for_frame(DETAIL_PICMAN, timeout=2):
            print('  弹层已关闭')
            break
    else:
        print('  弹层一直没关，收尾关掉')
        try:
            session.evaluate(DETAIL_CLOSE_BUTTON)
        except cdp.CdpError:
            pass

    # 等一会儿再读，排除"要过一会儿才刷新"
    for wait in (3, 10, 20):
        time.sleep(wait if wait == 3 else wait - 3 if wait == 10 else 10)
        after = session.evaluate(SURVEY) or {}
        print()
        print(f'=== 插入后（累计约 {wait + 10}s）===')
        print(json.dumps({k: v for k, v in after.items() if k != 'htmlTail'},
                         ensure_ascii=False, indent=2))
        print(f'  HTML 尾部：...{after.get("htmlTail")}')
        if after.get('htmlImgs') != before.get('htmlImgs'):
            print('  → 图数变了')
            break

    clip_shot(session, (after or {}).get('hostRect'),
              PROJECT_ROOT / 'artifacts' / 'detail-after-insert.png', '插入后')

    print()
    print('=== 差异 ===')
    for key in ('htmlLen', 'htmlImgs', 'hostHtmlLen', 'hostCdnImgs', 'hostAnyImgs',
                'hostBgImages', 'hostBlockCount', 'hostTextLen'):
        left, right = before.get(key), (after or {}).get(key)
        flag = '  ← 变了' if left != right else ''
        print(f'  {key:>14}: {left} → {right}{flag}')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

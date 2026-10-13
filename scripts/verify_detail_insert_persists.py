"""决定性实验：插进去的详情图，到底会不会被保存。

已知：点「插入图片」之后弹层关闭、详情区 DOM 变了，但 TinyMCE 的 `getContent()`
一直是 10 张 —— 那份 HTML 是打开抽屉时的快照，新图进的是"快捷编辑"的模块层。

所以问不出"图数变没变"是靠不住的，得让**服务端**来回答：
  插 1 张 → 点保存草稿 → 重载 → 回读。

重载后 TinyMCE 的内容是服务端保存的那一份（这一点前面已经证实：重载前读到的 10 张
就是服务端存的），所以：
  * 重载后变 11 张 → 插入真的落库了，功能成立
  * 重载后还是 10 张 → 插入被丢掉了，或者被「高级编辑」那份过期快照覆盖了

同时把模块层的结构打出来，好找一个可靠的"一屏一块"计数口径。
副作用：这次会**保存草稿**（用户已同意发布，保存严格弱于发布）。
不动发布按钮。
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
    DETAIL_PICMAN,
    DETAIL_PICKER_PROGRESS,
    DETAIL_SCENE,
    DETAIL_UPLOADER_READY,
    DETAIL_INSERT_BUTTON,
    CdpBrowserDriver,
)

PORT = 9222
DRAFT = '6aa66093e4b0b49e2e8873c4'
FORM_READY = ("!!([...document.querySelectorAll('input,textarea')]"
              ".find(el => (el.placeholder || '').includes('产品名称')))")
FOLDER = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
          r"\彩盒类图片\彩盒详情页（使用时需更换产品信息处对应主图）\images")

READ = r"""
(() => {
  const eds = (window.tinymce && window.tinymce.editors) || [];
  let html = '';
  try { html = eds[0] ? (eds[0].getContent() || '') : ''; } catch (e) { html = ''; }
  const host = document.querySelector('.description-editor');
  const block = document.querySelector('.description-editor .amaze-editor-block')
              || document.querySelector('.amaze-editor-block');
  let bg = 0, blockHtml = 0, kids = [];
  if (host) {
    for (const el of host.querySelectorAll('*')) {
      if (/alicdn|cbu01/.test(getComputedStyle(el).backgroundImage || '')) bg += 1;
    }
  }
  if (block) {
    blockHtml = block.outerHTML.length;
    // 模块列表的直接子元素：找"一屏一块"的容器
    for (const child of block.children) {
      kids.push({
        cls: String(child.className || '').slice(0, 44),
        children: child.children.length,
        imgs: child.querySelectorAll('img').length,
        text: (child.innerText || '').replace(/\s+/g, '').slice(0, 16),
      });
    }
  }
  return {
    htmlLen: html.length,
    htmlImgs: (html.match(/<img\b/gi) || []).length,
    hostCdnBackgrounds: bg,
    blockFound: !!block,
    blockHtmlLen: blockHtml,
    blockChildren: kids.length,
    blockChildOutline: kids.slice(0, 14),
  };
})()
"""


def read(session: cdp.CdpSession, label: str) -> dict:
    state = session.evaluate(READ) or {}
    print(f'  [{label}] TinyMCE 长度={state.get("htmlLen")} 图={state.get("htmlImgs")} 张'
          f' | 模块层 HTML={state.get("blockHtmlLen")} 子块={state.get("blockChildren")}'
          f' | CDN 背景={state.get("hostCdnBackgrounds")}')
    return state


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    images = sorted(p for p in Path(FOLDER).iterdir() if p.suffix.lower() == '.jpg')[:1]
    driver = CdpBrowserDriver(PORT, DRAFT)
    driver.attach(DRAFT)
    session = driver._page()  # noqa: SLF001 - 诊断脚本直接用底层会话
    session.send('Page.bringToFront', timeout=8)
    time.sleep(1.0)

    print('=== 1. 当前状态 ===')
    before = read(session, '插入前')
    if before.get('blockChildOutline'):
        print('    模块层子块结构（前 14 个）：')
        for kid in before['blockChildOutline']:
            print(f"      .{kid['cls']!r:50} 子={kid['children']} 图={kid['imgs']}"
                  f" 文本={kid['text']!r}")

    print()
    print(f'=== 2. 插 1 张详情图（{images[0].name}）===')
    box = cdp.element_center(session, DETAIL_INSERT_BUTTON)
    try:
        session.click(box['x'], box['y'])
    except cdp.CdpError:
        session.evaluate(f"(() => {{ const b = {DETAIL_INSERT_BUTTON}; if (b) b.click(); }})()")
    time.sleep(4)

    frame = session.wait_for_frame(DETAIL_SCENE, timeout=20)
    if not frame:
        print('  弹层没开起来，中止')
        driver.close()
        return 1
    context = None
    deadline = time.time() + 30
    while time.time() < deadline:
        context = session.isolated_context(frame, 'persist-check')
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
    for _ in range(20):
        time.sleep(2)
        progress = session.evaluate(DETAIL_PICKER_PROGRESS, context_id=context) or {}
        if int(progress.get('selected') or 0) >= 1:
            break
    session.evaluate("(() => { const b = document.querySelector('a.button.submit');"
                     " if (b) b.click(); })()", context_id=context)
    for _ in range(45):
        time.sleep(2)
        if not session.wait_for_frame(DETAIL_PICMAN, timeout=2):
            break
    time.sleep(3)

    print()
    print('=== 3. 插入后（未保存）===')
    middle = read(session, '插入后')

    print()
    print('=== 4. 保存草稿 ===')
    result = driver.save_draft()
    print(f"  保存结果：{result.get('status')} —— {result.get('detail')}")
    print(f"  草稿编号：{result.get('draft_id')}")

    print()
    print('=== 5. 重载，回读服务端保存的那一份 ===')
    driver.reload()
    time.sleep(2)
    after = read(session, '重载后')

    print()
    print('=== 结论 ===')
    print(f"  插入前 TinyMCE 图数：{before.get('htmlImgs')}")
    print(f"  保存重载后 TinyMCE 图数：{after.get('htmlImgs')}")
    if after.get('htmlImgs') == before.get('htmlImgs'):
        print('  → 没变：插入的图没有落库（或保存时被「高级编辑」的过期快照盖掉了）')
    elif after.get('htmlImgs') == before.get('htmlImgs') + 1:
        print('  → 多 1 张：插入落库成功，功能成立')
    else:
        print('  → 变了但数目不是 +1，需要人工核对')

    driver.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

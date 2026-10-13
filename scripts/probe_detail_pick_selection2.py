"""第五阶段侦察（第二版）：传完之后"选中"这一步到底是什么形态。

上一版把作用域限制在 `.uploader` 里，结果一张缩略图都没读到 —— 说明
传完的图不在 `.uploader` 容器内，而在相册列表区。这一版：
  1. 全帧范围找图（含 background-image 和 data-* 属性）
  2. 把"共 N 张"计数所在容器的 outerHTML 整块 dump 出来，直接看结构
  3. 全帧找所有"像选中态"的 class
  4. 顺手截一张图给视觉模型看

**仍然不点「插入图片」**，详情内容不变。副作用只有图片进相册（可删）。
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
PICMAN = 'picman.1688.com'
READY_PROBE = ("!!([...document.querySelectorAll('input,textarea')]"
               ".find(el => (el.placeholder || '').includes('产品名称')))")
INSERT_BUTTON = ("[...document.querySelectorAll('button')]"
                 ".find(x => (x.textContent || '').trim() === '插图片')")
DETAIL_DIR = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
              r"\彩盒类图片\彩盒详情页（使用时需更换产品信息处对应主图）\images")

FRAME_STATE = r"""
(() => {
  const out = {};

  // 1) 全帧找图：src / data-src / background-image 三种都算
  const bySrc = [...document.querySelectorAll('img')]
    .map(i => i.src || '').filter(s => /alicdn|cbu01/.test(s));
  const byData = [...document.querySelectorAll('[data-src],[data-url],[data-image]')]
    .map(e => e.getAttribute('data-src') || e.getAttribute('data-url') || e.getAttribute('data-image') || '')
    .filter(s => /alicdn|cbu01/.test(s));
  const byBg = [];
  for (const el of document.querySelectorAll('*')) {
    const bg = getComputedStyle(el).backgroundImage || '';
    if (/alicdn|cbu01/.test(bg)) byBg.push(bg.slice(0, 90));
    if (byBg.length >= 20) break;
  }
  out.imgCount = bySrc.length;
  out.imgBySrcTail = bySrc.slice(-4).map(s => s.slice(-46));
  out.byData = byData.slice(0, 6).map(s => s.slice(-40));
  out.byBg = byBg.slice(0, 6);
  out.thumbLike = document.querySelectorAll('[class*=thumb],[class*=photo],[class*=pic],[class*=item]').length;

  // 2) 「共 N 张」所在容器整块 dump（结构真相在这里）
  let holder = null;
  for (const el of document.querySelectorAll('*')) {
    if (el.children.length === 0 && /共\s*\d+\s*张/.test(el.textContent || '')) { holder = el; break; }
  }
  out.counterText = holder ? (holder.textContent || '').trim().slice(0, 40) : null;
  let box = holder;
  for (let i = 0; i < 4 && box && box.parentElement; i++) box = box.parentElement;
  out.containerCls = box ? String(box.className || '').slice(0, 80) : null;
  out.containerHtml = box ? box.outerHTML.replace(/\s+/g, ' ').slice(0, 2600) : null;

  // 3) 全帧"像选中态"的元素
  const marks = [];
  for (const el of document.querySelectorAll('*')) {
    const cls = String(el.className || '');
    if (!/select|check|active|chosen|picked|current/i.test(cls)) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    marks.push({ tag: el.tagName.toLowerCase(), cls: cls.slice(0, 60),
                 w: Math.round(r.width), h: Math.round(r.height),
                 x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) });
    if (marks.length >= 20) break;
  }
  out.selectedish = marks;
  out.checkboxes = [...document.querySelectorAll('input[type=checkbox]')]
    .map(c => ({ checked: !!c.checked, cls: String(c.className || '').slice(0, 40) })).slice(0, 10);

  const submit = document.querySelector('a.button.submit');
  out.submit = submit ? {
    text: (submit.textContent || '').trim().slice(0, 16),
    clsDisabled: /disab/i.test(String(submit.className || '')),
  } : null;
  out.bodyHead = (document.body.innerText || '').replace(/\s+/g, ' ').slice(120, 420);
  return out;
})()
"""

CLOSE_BUTTON = ("[...document.querySelectorAll('a,button,span,i,em,div')]"
                ".filter(e => (e.textContent || '').trim() === '关闭')"
                ".filter(e => { const r = e.getBoundingClientRect();"
                " return r.width > 0 && r.height > 0 && r.width < 90; })[0]")


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DETAIL_DIR)
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in ('.jpg', '.png'))
    pushed = files[:3]
    print(f'将推入 {len(pushed)} 张：{[p.name for p in pushed]}')

    _target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.2)

    box = cdp.element_center(session, INSERT_BUTTON)
    try:
        session.click(box['x'], box['y'])
    except cdp.CdpError:
        session.evaluate(f"(() => {{ const b = {INSERT_BUTTON}; if (b) b.click(); }})()")
    time.sleep(4)

    frame = session.wait_for_frame(PICMAN, timeout=20)
    if not frame:
        print('弹层没开起来，中止')
        session.close()
        return 1

    context = None
    deadline = time.time() + 30
    while time.time() < deadline:
        context = session.isolated_context(frame, 'detail-pick-probe2')
        if session.evaluate("!!document.querySelector('.uploader')", context_id=context):
            break
        time.sleep(1.0)

    session.evaluate("(() => { const t = document.querySelector('li.tab-upload');"
                     " if (t) t.click(); })()", context_id=context)
    time.sleep(1.5)

    handle = cdp.element_handle(
        session, "document.querySelector('.uploader input[type=file]')", context_id=context)
    session.set_file_input(handle, [str(p) for p in pushed])
    print('文件已推入，等待上传完成…')

    state = {}
    for step in range(20):
        time.sleep(2)
        state = session.evaluate(FRAME_STATE, context_id=context) or {}
        print(f'  [{(step + 1) * 2:>3}s] img={state.get("imgCount")} '
              f'thumbLike={state.get("thumbLike")} 计数={state.get("counterText")}')
        if state.get('counterText'):
            break

    print()
    print('=== 全帧找图 ===')
    print(f'  <img> 命中 {state.get("imgCount")} 张，尾部：{state.get("imgBySrcTail")}')
    print(f'  data-* 命中：{state.get("byData")}')
    print(f'  background-image 命中：{state.get("byBg")}')
    print(f'  「像缩略图」的元素数：{state.get("thumbLike")}')

    print()
    print('=== 「共 N 张」所在容器结构 ===')
    print(f'  counterText={state.get("counterText")!r}  containerCls={state.get("containerCls")!r}')
    print('  HTML:')
    html = state.get('containerHtml') or '(没找到)'
    for i in range(0, len(html), 160):
        print('    ' + html[i:i + 160])

    print()
    print('=== "像选中态"的元素 ===')
    for mark in (state.get('selectedish') or []):
        print(f'  <{mark["tag"]}> {mark["cls"]!r} {mark["w"]}x{mark["h"]} @({mark["x"]},{mark["y"]})')
    print(f'  checkbox：{state.get("checkboxes")}')
    print(f'  提交按钮：{state.get("submit")}')

    # 截图给视觉模型看
    try:
        session.send('Page.bringToFront', timeout=6)
        time.sleep(0.6)
        (PROJECT_ROOT / 'artifacts' / 'picker-after-upload.png').write_bytes(session.screenshot())
        print()
        print('截图：artifacts/picker-after-upload.png')
    except cdp.CdpError as error:
        print(f'截图失败：{error}')

    if len(sys.argv) > 2 and sys.argv[2] == '--keep-open':
        print()
        print('按 --keep-open：保留弹层，不关闭')
        session.close()
        return 0

    print()
    try:
        close = cdp.element_center(session, CLOSE_BUTTON)
        session.click(close['x'], close['y'])
        time.sleep(1.5)
        still = session.wait_for_frame(PICMAN, timeout=4)
        print('弹层已关闭（未插入、未保存）' if not still else '弹层可能还在，请手工点掉')
    except cdp.CdpError as error:
        print(f'自动关闭失败（{error}），请手工点掉')

    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""第五阶段侦察：详情页 picman 弹层里，"传完之后要不要勾选"。

前四阶段已经确认：详情页「插图片」= 主图同款 picman（sceneType=hexwork），
`li.tab-upload` / `.uploader input[type=file]`（multiple=true）/ `a.button.submit` 三件套齐全，
而且单张推进去 2 秒就成功。

但主图那套代码只推一张、传完直接点提交。详情页要一次推 N 张，
所以必须弄清**有没有"选中"这一步**：
  - 传上去的图是自动选中，还是要手动勾？
  - `a.button.submit` 在没选中时是不是禁用/无效？
  - 选中状态在 DOM 里长什么样（class？checkbox？）？

判据全部取页面事实，不看提示文案。

**这个脚本不点「插入图片」** —— 详情内容一个字符都不变。
唯一副作用：这几张图会进阿里图片空间（相册里可删）。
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
# 就绪判据用"标题输入框出现"，**不能用 readyState === 'complete'**：
# 1688 的发布页（尤其 industry/publish.htm）会长期停在 'interactive'，
# 拿 readyState 当门槛会把"已经能用"的页误判成"没渲染"。
READY_PROBE = ("!!([...document.querySelectorAll('input,textarea')]"
               ".find(el => (el.placeholder || '').includes('产品名称')))")

INSERT_BUTTON = ("[...document.querySelectorAll('button')]"
                 ".find(x => (x.textContent || '').trim() === '插图片')")

DETAIL_DIR = (r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"
              r"\彩盒类图片\彩盒详情页（使用时需更换产品信息处对应主图）\images")

# 弹层结构：图数、以及所有"像选中状态"的元素
PICKER_STATE = r"""
(() => {
  const scope = document.querySelector('.uploader') || document.body;
  const imgs = [...scope.querySelectorAll('img')]
    .filter(i => /alicdn|cbu01/.test(i.src || ''));

  // 所有 class 里带 select/check/active/chosen/current 的元素 —— 选中态通常在其中
  const marks = [];
  for (const el of scope.querySelectorAll('*')) {
    const cls = String(el.className || '');
    if (!/select|check|active|chosen|current|picked/i.test(cls)) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    marks.push({
      tag: el.tagName.toLowerCase(),
      cls: cls.slice(0, 70),
      w: Math.round(r.width), h: Math.round(r.height),
      x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
    });
    if (marks.length >= 22) break;
  }

  const submit = document.querySelector('a.button.submit');
  const sr = submit ? submit.getBoundingClientRect() : null;

  // 图的外层容器（点它多半就是选中）
  const items = [];
  for (const img of imgs) {
    let box = img.parentElement;
    for (let i = 0; i < 4 && box && box.parentElement; i++) {
      if (box.querySelectorAll('img').length === 1 && box.getBoundingClientRect().width > 40) break;
      box = box.parentElement;
    }
    if (!box) continue;
    const r = box.getBoundingClientRect();
    items.push({
      cls: String(box.className || '').slice(0, 60),
      w: Math.round(r.width), h: Math.round(r.height),
      x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
      src: (img.src || '').slice(-40),
    });
    if (items.length >= 8) break;
  }

  const text = (document.body.innerText || '').replace(/\s+/g, ' ');
  return {
    imageCount: imgs.length,
    submit: submit ? {
      text: (submit.textContent || '').trim().slice(0, 20),
      cls: String(submit.className || '').slice(0, 60),
      visible: !!sr && sr.width > 0 && sr.height > 0,
      disabledAttr: submit.getAttribute('disabled') !== null,
      clsDisabled: /disab/i.test(String(submit.className || '')),
    } : null,
    selectedishMarks: marks,
    itemBoxes: items,
    // 「已选/共 N 张」这类计数文案
    counters: (text.match(/已选[^ ]{0,12}|共\s*\d+\s*张|选择\d+张/g) || []).slice(0, 8),
    checkboxes: [...scope.querySelectorAll('input[type=checkbox]')].map(c => ({
      checked: !!c.checked, cls: String(c.className || '').slice(0, 40),
    })).slice(0, 12),
    bodyHead: text.slice(0, 400),
  };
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
    files = sorted(p for p in folder.iterdir()
                   if p.suffix.lower() in ('.jpg', '.jpeg', '.png'))
    if len(files) < 2:
        print(f'目录里图片不足 2 张：{folder}')
        return 2
    pushed = files[:2]
    print(f'将推入 {len(pushed)} 张：{[p.name for p in pushed]}')

    _target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.2)

    # 1) 打开详情页的插图片弹层
    box = cdp.element_center(session, INSERT_BUTTON)
    print(f'「插图片」位置：({box["x"]:.0f}, {box["y"]:.0f})')
    try:
        session.click(box['x'], box['y'])
    except cdp.CdpError as error:
        print(f'真实点击失败（{error}）→ 回退 JS click')
        session.evaluate(
            f"(() => {{ const b = {INSERT_BUTTON}; if (b) b.click(); }})()")
    time.sleep(4)

    frame = session.wait_for_frame(PICMAN, timeout=20)
    if not frame:
        print('弹层没开起来，中止')
        session.close()
        return 1
    print(f'picman 帧：{frame[:8]}')

    # 2) 等上传器就绪，并确认这是详情页的 sceneType
    context = None
    info = {}
    deadline = time.time() + 30
    while time.time() < deadline:
        context = session.isolated_context(frame, 'detail-pick-probe')
        info = session.evaluate(
            "({url: location.href, ready: !!document.querySelector('.uploader')})",
            context_id=context) or {}
        if info.get('ready'):
            break
        time.sleep(1.0)
    print(f'帧地址：{info.get("url", "")[:150]}')
    print(f'sceneType=hexwork：{"是" if "hexwork" in info.get("url", "") else "否 ← 不是详情页弹层！"}')

    # 3) 点「我的电脑」页签
    clicked = session.evaluate(
        "(() => { const t = document.querySelector('li.tab-upload');"
        " if (!t) return false; t.click(); return true; })()", context_id=context)
    print(f'「我的电脑」页签：{"已点击" if clicked else "未找到"}')
    time.sleep(1.5)

    before = session.evaluate(PICKER_STATE, context_id=context) or {}
    print()
    print(f'=== 推文件前 ===')
    print(f'  相册图数={before.get("imageCount")}  提交按钮={json.dumps(before.get("submit"), ensure_ascii=False)}')
    print(f'  选中态元素={len(before.get("selectedishMarks") or [])} 个，checkbox={len(before.get("checkboxes") or [])} 个')

    # 4) 一次推入两张
    handle = cdp.element_handle(
        session, "document.querySelector('.uploader input[type=file]')", context_id=context)
    session.set_file_input(handle, [str(p) for p in pushed])
    print()
    print('文件已推入，等待上传…')

    baseline = before.get('imageCount', 0)
    result = {}
    for step in range(20):
        time.sleep(2)
        result = session.evaluate(PICKER_STATE, context_id=context) or {}
        print(f'  [{(step + 1) * 2:>3}s] 图数={result.get("imageCount")}'
              f'  提交可见={((result.get("submit") or {}).get("visible"))}'
              f'  禁用={((result.get("submit") or {}).get("clsDisabled"))}'
              f'  计数={result.get("counters")}')
        if result.get('imageCount', 0) >= baseline + len(pushed):
            break

    print()
    print('=== 推文件后（关键：有没有"选中"这一步）===')
    print(json.dumps({
        'imageCount': result.get('imageCount'),
        'submit': result.get('submit'),
        'counters': result.get('counters'),
        'checkboxes': result.get('checkboxes'),
    }, ensure_ascii=False, indent=2))

    print()
    print('--- 所有"像选中态"的元素 ---')
    for mark in (result.get('selectedishMarks') or []):
        print(f'  <{mark["tag"]}> {mark["cls"]!r} {mark["w"]}x{mark["h"]} @({mark["x"]},{mark["y"]})')

    print()
    print('--- 图片容器（点它多半就是选中）---')
    for item in (result.get('itemBoxes') or []):
        print(f'  {item["w"]}x{item["h"]} @({item["x"]},{item["y"]}) {item["cls"]!r} ...{item["src"]}')

    print()
    print('--- 弹层正文头部 ---')
    print('  ' + str(result.get('bodyHead'))[:400])

    # 5) 还原：只关弹层，不点插入、不保存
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

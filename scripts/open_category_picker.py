"""点开「修改类目」的确认弹窗，进到类目选择器，把它的结构 dump 出来。

上一步已经确认：点「修改类目」会弹出一个「温馨提示」——
"重选类目可能导致部分信息丢失，继续吗？"，带一个已勾选的「暂存草稿后继续」，
底部是取消 / 确认。这个弹窗不吃 `.next-dialog` 那套选择器，所以之前没探测到。

判断元素可见性一律用尺寸，**不用 `offsetParent !== null`** ——
弹层基本都是 fixed 定位，offsetParent 恒为 null，用它过滤会把按钮全滤掉。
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

MODIFY_LINK = ("[...document.querySelectorAll('a,span,button')]"
               ".filter(e => (e.textContent || '').trim() === '修改类目')[0]")


def clickable(selector_js: str, max_width: int = 240) -> str:
    """按尺寸判断可见 + 限制宽度，避免命中包住整行的容器。"""
    return (f"(() => {{ const list = {selector_js}; "
            f"const el = list.filter(e => {{ const r = e.getBoundingClientRect(); "
            f"return r.width > 0 && r.width < {max_width} && r.height > 0; }})[0]; "
            f"return el; }})()")


CONFIRM_BUTTON = (
    # 文案要做空白归一化再比：平台在中文按钮里插了空格，实际是「取 消确 认」，
    # 用 trim() 精确比较永远匹配不到（踩过一次，表现为"弹窗明明开着却说找不到确认按钮"）。
    "(() => { const el = [...document.querySelectorAll('button,a,span,div')]"
    ".filter(e => (e.textContent || '').replace(/\\s+/g, '') === '确认')"
    ".filter(e => { const r = e.getBoundingClientRect();"
    " return r.width > 0 && r.width < 200 && r.height > 0; })[0];"
    " return el; })()")

DIALOG_STATE = r"""
(() => {
  const out = { dialogs: [], masked: false };
  const overlays = [...document.querySelectorAll('div')].filter(el => {
    const cls = String(el.className || '');
    const r = el.getBoundingClientRect();
    return r.width > 600 && r.height > 300 && /mask|overlay/i.test(cls);
  });
  out.masked = overlays.length > 0;
  for (const el of document.querySelectorAll('div,section,form')) {
    const r = el.getBoundingClientRect();
    if (r.width < 260 || r.height < 120) continue;
    const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
    if (!/类目|品类|选择|搜索/.test(text)) continue;
    if (text.length > 900) continue;
    out.dialogs.push({
      cls: String(el.className || '').slice(0, 70),
      w: Math.round(r.width), h: Math.round(r.height),
      inputs: el.querySelectorAll('input').length,
      text: text.slice(0, 500),
    });
    if (out.dialogs.length >= 5) break;
  }
  return out;
})()
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    target, session = cdp.pick_healthy_page(PORT, 'publish.htm', READY_PROBE)
    print(f'已连接 {target["id"][:8]}')
    session.send('Page.bringToFront', timeout=10)
    time.sleep(1.0)

    state = session.evaluate(DIALOG_STATE) or {}
    if state.get('masked'):
        print('页面上已有遮罩（上次的弹窗还开着），直接找确认按钮')
    else:
        print('点「修改类目」')
        session.evaluate(
            "(() => { const el = [...document.querySelectorAll('a,span,button')]"
            ".filter(e => (e.textContent || '').trim() === '修改类目')[0];"
            " if (el) { el.click(); return true; } return false; })()")
        time.sleep(3.5)

    try:
        box = cdp.element_center(session, CONFIRM_BUTTON)
    except cdp.CdpError as error:
        print(f'没找到「确认」按钮：{error}')
        print('当前页面片段：' + json.dumps(
            session.evaluate(DIALOG_STATE), ensure_ascii=False)[:600])
        session.close()
        return 1
    print(f'「确认」按钮位置：({box["x"]:.0f}, {box["y"]:.0f})')
    session.click(box['x'], box['y'])
    time.sleep(5)

    print(f'点击后地址：{session.evaluate("location.href")}')
    print()
    result = session.evaluate(DIALOG_STATE) or {}
    print(f'仍有遮罩：{result.get("masked")}')
    print(f'读到 {len(result.get("dialogs") or [])} 个疑似选择器区块：')
    for index, item in enumerate(result.get('dialogs') or [], 1):
        print(f'  {index}. {item["w"]}x{item["h"]} {item["cls"]!r}　输入框 {item["inputs"]}')
        print(f'     {item["text"][:400]}')
    session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

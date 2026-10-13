"""读清楚主图区那 5 个槽各自是什么：普通主图槽 / 白底图槽 / 视频位。

只读。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

PORT = 9222

SLOTS = """
(() => {
  const out = [];
  const slots = [...document.querySelectorAll('.module-picture-cover-wrapper')];
  slots.forEach((slot, i) => {
    // 往上找带小标题的模块，看这一片属于哪个版块
    let node = slot, section = null;
    for (let k = 0; k < 10 && node && node.parentElement; k++) {
      node = node.parentElement;
      const head = node.querySelector(':scope > .module-block-title');
      if (head) { section = (head.textContent || '').replace(/\\s+/g, '').slice(0, 18); break; }
    }
    const r = slot.getBoundingClientRect();
    out.push({
      index: i + 1,
      section: section,
      text: (slot.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 26),
      hasImg: !!slot.querySelector('img'),
      buttons: [...slot.querySelectorAll('span,button,a')]
        .map(e => (e.textContent || '').replace(/\\s+/g, '').trim())
        .filter(t => t && t.length <= 8 && /添加|抠|白底|删除|替换/.test(t)),
      w: Math.round(r.width), h: Math.round(r.height),
    });
  });
  // 主图区外层的文字（平台对这几张图的说明）
  const hints = [...document.querySelectorAll('*')]
    .filter(el => el.children.length === 0 && el.offsetParent)
    .map(el => (el.textContent || '').replace(/\\s+/g, ' ').trim())
    .filter(t => t && t.length < 60 && /主图|白底图|建议|800px|比例/.test(t))
    .slice(0, 12);
  return {slots: out, hints: [...new Set(hints)]};
})()
"""


def main() -> int:
    tabs = [t for t in cdp.list_targets(PORT) if t.get("type") == "page"]
    target = next((t for t in tabs if "publish.htm" in (t.get("url") or "")
                   and "draftId=" not in (t.get("url") or "")), None)
    if target is None:
        print("没找到未保存的新建表单页")
        return 1
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)
        print(json.dumps(session.evaluate(SLOTS, timeout=20), ensure_ascii=False, indent=2))
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

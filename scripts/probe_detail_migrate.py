"""只读探查第三段：验证「迁移到新版」会不会把详情区换成带「插图片」的新编辑器。

为什么要验：详情图那一步找的是文本精确等于「插图片」的 button。
本页的详情区实际是**老版 TinyMCE**（插入图片是个无文字的图标按钮 `mce_image`），
旁边挂着「迁移到新版（推荐）」。如果新版才叫「插图片」，那正确做法是
**先点迁移、再走原来的详情上传流程**，而不是去适配老编辑器。

这一页是**没保存过的新建表单**，点迁移不会落库；脚本只点这一个按钮，不碰别的。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222

FIND_INSERT = """
(() => {
  const exact = [...document.querySelectorAll('button')]
    .filter(e => (e.textContent || '').trim() === '插图片');
  const box = document.querySelector('.smartDesignEditor, .design-editor');
  const boxRect = box ? box.getBoundingClientRect() : null;
  return {
    insert_buttons: exact.length,
    insert_visible: exact.filter(e => {
      const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0;
    }).length,
    new_editor: boxRect ? Math.round(boxRect.width) + 'x' + Math.round(boxRect.height) : 'absent',
    tiny: document.querySelectorAll('.description-editor .mceButton').length,
  };
})()
"""


def main() -> None:
    targets = [
        t for t in cdp.list_targets(CDP_PORT)
        if t.get("type") == "page" and "publish.htm" in t.get("url", "")
    ]
    if not targets:
        raise SystemExit("没有打开的发布页")
    session = cdp.CdpSession(targets[0]["webSocketDebuggerUrl"], timeout=30)

    print("点击前:", session.evaluate(FIND_INSERT))

    clicked = session.evaluate("""
(() => {
  const btn = [...document.querySelectorAll('button')]
    .find(e => (e.innerText || '').includes('迁移到新版'));
  if (!btn) return 'button not found';
  btn.scrollIntoView({block: 'center'});
  return 'found: ' + (btn.innerText || '').trim().slice(0, 20);
})()
""")
    print("按钮:", clicked)
    if clicked == "button not found":
        session.close()
        return

    box = cdp.element_center(
        session,
        "[...document.querySelectorAll('button')]"
        ".find(e => (e.innerText || '').includes('迁移到新版'))",
    )
    session.click(box["x"], box["y"])

    for wait in (2, 4, 7, 11, 16):
        time.sleep(wait if wait == 2 else wait - 2)
        state = session.evaluate(FIND_INSERT)
        print(f"   +{wait}s: {state}")
        if state["insert_visible"]:
            break

    print("迁移后详情区的可见按钮:",
          session.evaluate("""
(() => {
  const root = document.querySelector('.module-cbu-description') || document.body;
  return [...root.querySelectorAll('button')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .slice(0, 10)
    .map(e => (e.innerText || '').trim().slice(0, 18) + ' <<< ' + String(e.className).slice(0, 40));
})()
"""))
    session.close()


if __name__ == "__main__":
    main()

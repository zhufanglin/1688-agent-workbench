"""对照实验：已有的草稿（3 张主图）上，图片弹层的上限是多少？

只读：打开弹层、读计数、关掉，不插入任何东西。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import ADD_IMAGE_SPAN  # noqa: E402

PORT = 9222
DRAFT = "6aa66093e4b0b49e2e8873c4"

READ = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const counter = text.match(/要插入的图片\\s*[（(]\\s*(\\d+)\\s*\\/\\s*(\\d+)\\s*[）)]/);
  return {counter: counter ? {selected: Number(counter[1]), limit: Number(counter[2])} : null,
          snippet: text.slice(0, 160)};
})()
"""


def wait_until(session, expression, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if session.evaluate(expression):
                return True
        except cdp.CdpError:
            pass
        time.sleep(0.5)
    return False


def main() -> int:
    target, session = cdp.pick_healthy_page(
        PORT, f"draftId={DRAFT}",
        "!!([...document.querySelectorAll('input,textarea')]"
        ".find(el => (el.placeholder || '').includes('产品名称')))")
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)

        filled = session.evaluate(
            "[...document.querySelectorAll('.module-picture-cover-wrapper')]"
            ".slice(0,5).filter(s => s.querySelector('img')).length")
        print(f"这个草稿已有 {filled} 张主图")

        box = cdp.element_center(session, ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        if not wait_until(session, "!!document.querySelector('.ui-dialog')"):
            print("弹层没出来（可能没有空槽）")
            return 1
        frame_id = session.wait_for_frame("picman.1688.com", timeout=30)
        context = session.isolated_context(frame_id, name="probe")
        time.sleep(3)
        print("弹层内计数：", json.dumps(session.evaluate(READ, context_id=context),
                                        ensure_ascii=False))
        try:
            print("截图：", (PROJECT_ROOT / "artifacts" / "picker-limit-old-draft.png").write_bytes(
                session.screenshot()) and "ok")
        except Exception as error:  # noqa: BLE001
            print("截图失败：", error)

        # 收掉弹层（不插入任何东西）
        session.evaluate("(() => { const c = document.querySelector('a.close');"
                         " if (c) c.click(); })()", context_id=context)
        time.sleep(1)
        session.evaluate("(() => { const b = [...document.querySelectorAll('a,button,span')]"
                         ".filter(e => ['取消', '关闭'].includes((e.textContent||'').trim()))"
                         ".filter(e => e.getBoundingClientRect().width > 0)[0];"
                         " if (b) b.click(); })()")
        time.sleep(1.5)
        print("弹层已关：", not session.evaluate("!!document.querySelector('.ui-dialog')"))
        print("主图数未变：", session.evaluate(
            "[...document.querySelectorAll('.module-picture-cover-wrapper')]"
            ".slice(0,5).filter(s => s.querySelector('img')).length"))
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

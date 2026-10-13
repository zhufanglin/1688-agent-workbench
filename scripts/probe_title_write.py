"""诊断：新建出来的草稿上，标题输入框为什么写不进去。

只读 + 一次真实的聚焦尝试（不保存）。用 elementFromPoint 判断"算出来的
点击坐标到底落在哪个元素上"，这是判断坐标类点击失败最快的办法。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import FORM_READY_PROBE, TITLE_FINDER  # noqa: E402

DRAFT_ID = "6aa8298be4b08b19d45f0f39"
PORT = 9222

DETAILS = f"""
(() => {{
  const el = ({TITLE_FINDER});
  if (!el) return {{found: false}};
  const before = el.getBoundingClientRect();
  el.scrollIntoView({{block: 'center'}});
  const after = el.getBoundingClientRect();
  const probe = {{x: after.x + after.width / 2, y: after.y + after.height / 2}};
  const hit = document.elementFromPoint(probe.x, probe.y);
  const inputs = [...document.querySelectorAll('input,textarea')].map(i => ({{
    tag: i.tagName.toLowerCase(),
    placeholder: (i.placeholder || '').slice(0, 24),
    maxLength: i.maxLength,
    value: (i.value || '').slice(0, 20),
    w: Math.round(i.getBoundingClientRect().width),
    h: Math.round(i.getBoundingClientRect().height),
    cls: String(i.className || '').slice(0, 30),
  }})).slice(0, 10);
  return {{
    found: true,
    outer: String(el.outerHTML).slice(0, 180),
    tag: el.tagName.toLowerCase(),
    placeholder: el.placeholder || null,
    maxLength: el.maxLength,
    value: el.value,
    rect_before: {{x: Math.round(before.x), y: Math.round(before.y),
                  w: Math.round(before.width), h: Math.round(before.height)}},
    rect_after: {{x: Math.round(after.x), y: Math.round(after.y),
                  w: Math.round(after.width), h: Math.round(after.height)}},
    viewport: {{w: innerWidth, h: innerHeight}},
    point: {{x: Math.round(probe.x), y: Math.round(probe.y)}},
    hit: hit ? (hit.tagName.toLowerCase() + '.' + String(hit.className || '').slice(0, 30)) : null,
    hit_is_title: hit === el,
    all_inputs: inputs,
    scrollY: Math.round(scrollY),
  }};
}})()
"""


def main() -> int:
    _t, session = cdp.pick_healthy_page(PORT, f"draftId={DRAFT_ID}", FORM_READY_PROBE)
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=8)
        time.sleep(1.0)
        data = session.evaluate(DETAILS, timeout=20)
        print(json.dumps(data, ensure_ascii=False, indent=2))

        point = data.get("point") or {}
        if data.get("found") and not data.get("hit_is_title"):
            print()
            print("坐标点到的不是标题框 —— 再等 1.5 秒（滚动可能还没停）重测：")
            time.sleep(1.5)
            again = session.evaluate(DETAILS, timeout=20)
            print("  rect_after:", again.get("rect_after"), "point:", again.get("point"))
            print("  落在:", again.get("hit"), "是标题框:", again.get("hit_is_title"))

        # 真的聚焦 + 打字，然后立刻读回（**不保存**）
        box = cdp.element_center(session, TITLE_FINDER)
        print()
        print("element_center 给的坐标：", box)
        session.click(box["x"], box["y"])
        time.sleep(0.5)
        focused = session.evaluate(
            "(() => { const el = document.activeElement;"
            " return el ? el.tagName.toLowerCase() + '.' + String(el.className||'').slice(0,30)"
            " : null; })()", timeout=15)
        print("点击后获得焦点的元素：", focused)
        session.type_text("测试标题写入")
        time.sleep(0.5)
        print("打字后标题框的值：", repr(session.evaluate(
            f"(() => {{ const el = ({TITLE_FINDER}); return el ? el.value : null; }})()",
            timeout=15)))
        print()
        print("（没有保存，页面上的改动关掉标签页就没了）")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""侦察 1688「新建商品」页：它长什么样、要不要先选类目、草稿号什么时候出现。

只开自己的标签页、只读；不填任何字段、不保存。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

CANDIDATES = [
    "https://offer-new.1688.com/popular/publish.htm?operator=new",
]

STATE = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const titleInput = [...document.querySelectorAll('input,textarea')]
    .find(el => (el.placeholder || '').includes('产品名称'));
  const namer = document.querySelector('.module-cat-namer');
  const draft = location.href.match(/draftId=([0-9a-zA-Z]+)/);
  return {
    url: location.href.slice(0, 200),
    ready: document.readyState,
    title: document.title.slice(0, 60),
    has_title_input: !!titleInput,
    title_value: titleInput ? titleInput.value.slice(0, 40) : null,
    save_button: !!document.getElementById('saveDraftButton'),
    publish_button: !!document.getElementById('submitFormButton'),
    category_text: namer ? namer.innerText.replace(/\\s+/g, ' ').slice(0, 60) : null,
    draft_id: draft ? draft[1] : null,
    attr_count: document.querySelectorAll('.decorate-cat-prop').length,
    main_slots: document.querySelectorAll('.module-picture-cover-wrapper').length,
    body: text.slice(0, 400),
  };
})()
"""


def main() -> int:
    port = 9222
    url = CANDIDATES[0]
    print(f"打开：{url}")
    target = cdp.open_tab(port, url)
    target_id = target.get("id")
    print(f"新标签页 {str(target_id)[:8]}")

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 75
        state: dict = {}
        while time.time() < deadline:
            try:
                state = session.evaluate(STATE) or {}
            except cdp.CdpError as error:
                print(f"  读取中… {str(error)[:60]}")
                time.sleep(2)
                continue
            if state.get("has_title_input") or state.get("category_text"):
                break
            time.sleep(2)

        print()
        print("=== 页面状态 ===")
        print(json.dumps(state, ensure_ascii=False, indent=2))

        # 有没有"选类目"的入口 / 类目选择器
        picker = session.evaluate("""(() => {
          const out = [];
          for (const el of document.querySelectorAll('a,button,span,div')) {
            const t = (el.textContent || '').replace(/\\s+/g, '').trim();
            if (!t || t.length > 12) continue;
            if (!/选择类目|修改类目|更换类目|发布产品|新建商品/.test(t)) continue;
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.width > 300) continue;
            out.push({text: t, tag: el.tagName.toLowerCase(),
                      cls: String(el.className || '').slice(0, 40),
                      x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)});
            if (out.length >= 8) break;
          }
          return out;
        })()""")
        print()
        print("=== 类目相关入口 ===")
        print(json.dumps(picker or [], ensure_ascii=False, indent=2))

        shot = session.screenshot()
        out = PROJECT_ROOT / "artifacts" / "new-product-page.png"
        out.write_bytes(shot)
        print(f"\n截图：{out}")
    finally:
        session.close()

    print()
    print("=== 所有标签页 ===")
    for tab in cdp.list_targets(port):
        if tab.get("type") == "page":
            print("  ", tab["id"][:8], "|", (tab.get("title") or "")[:26],
                  "|", (tab.get("url") or "")[:95])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

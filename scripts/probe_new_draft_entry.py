"""走完「选类目 → 确认」，看落到哪个地址。

**不填字段、不保存、不发布**。确认之后是一个空白的新建商品表单，
不点保存就什么都不会进店铺。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

URL = "https://offer-new.1688.com/select.htm"
LEAF = "纸盒"

STATE = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const titleInput = [...document.querySelectorAll('input,textarea')]
    .find(el => (el.placeholder || '').includes('产品名称'));
  const namer = document.querySelector('.module-cat-namer');
  const draft = location.href.match(/draftId=([0-9a-zA-Z]+)/);
  const cat = location.href.match(/catId=(\\d+)/);
  return {
    url: location.href.slice(0, 220),
    ready: document.readyState,
    has_title_input: !!titleInput,
    save_button: !!document.getElementById('saveDraftButton'),
    publish_button: !!document.getElementById('submitFormButton'),
    category_text: namer ? namer.innerText.replace(/\\s+/g, ' ').slice(0, 60) : null,
    draft_id: draft ? draft[1] : null,
    cat_id: cat ? cat[1] : null,
    error: /系统错误|SYS_ERROR|出错啦/.test(text),
    body: text.slice(0, 200),
  };
})()
"""


def center(session, expression):
    return session.evaluate(
        "(() => { const el = %s; if (!el) return null;"
        " const r = el.getBoundingClientRect();"
        " return {x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)}; })()"
        % expression, timeout=15)


def button_state(session):
    return session.evaluate("""(() => {
      const btn = [...document.querySelectorAll('button')]
        .find(b => (b.textContent || '').replace(/\\s+/g, '').includes('确认类目'));
      if (!btn) return null;
      const r = btn.getBoundingClientRect();
      return {disabled: btn.disabled === true, x: Math.round(r.x + r.width / 2),
              y: Math.round(r.y + r.height / 2)};
    })()""", timeout=15)


def main() -> int:
    port = 9222
    target = cdp.open_tab(port, URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        session.send("Page.bringToFront", timeout=10)
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                if session.evaluate("!!document.querySelector('a.recommand-cat')", timeout=12):
                    break
            except cdp.CdpError:
                pass
            time.sleep(2)
        time.sleep(1.0)

        for label, expression in (
            ("加工定制", """[...document.querySelectorAll('input.ant-radio-input')]
                .find(r => r.value === 'factory_products')"""),
            (LEAF, """[...document.querySelectorAll('a.recommand-cat')]
                .find(a => (a.textContent || '').trim() === '%s')""" % LEAF),
        ):
            box = center(session, expression)
            print(f"真实鼠标点「{label}」@ {box}")
            if box:
                session.click(box["x"], box["y"])
                time.sleep(2.0)

        state = button_state(session)
        print("确认按钮：", state)
        if not state or state["disabled"]:
            print("按钮还是禁用的，停在这里")
            return 1

        session.click(state["x"], state["y"])
        print("已点「确认类目继续完善」，观察页面…")

        deadline = time.time() + 75
        current: dict = {}
        while time.time() < deadline:
            time.sleep(3)
            try:
                current = session.evaluate(STATE, timeout=15) or {}
            except cdp.CdpError:
                print("  （导航中，读不到）")
                continue
            print("  url=", current.get("url", "")[:110])
            if current.get("has_title_input") or current.get("error"):
                break

        print()
        print("=== 确认之后 ===")
        print(json.dumps(current, ensure_ascii=False, indent=2))
        try:
            (PROJECT_ROOT / "artifacts" / "new-product-form.png").write_bytes(
                session.screenshot())
            print("截图：artifacts/new-product-form.png")
        except Exception as error:  # noqa: BLE001
            print("截图失败：", error)
        print()
        print("=== 本次打开的全部标签页 ===")
        for tab in cdp.list_targets(port):
            if tab.get("type") == "page":
                print("  ", tab["id"][:8], "|", (tab.get("title") or "")[:26],
                      "|", (tab.get("url") or "")[:100])
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

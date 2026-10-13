"""阶段 A 实验：新建商品 → 选商品类型 → 选类目 → 确认，然后看落到哪个页面。

**不填任何字段、不保存、不发布**。只回答一个问题：确认类目之后，
浏览器是停在 operator=new 的空白表单页，还是直接拿到了 draftId。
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
PRODUCT_TYPE = "加工定制"
CATEGORY = "纸盒"

STATE = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const titleInput = [...document.querySelectorAll('input,textarea')]
    .find(el => (el.placeholder || '').includes('产品名称'));
  const namer = document.querySelector('.module-cat-namer');
  const draft = location.href.match(/draftId=([0-9a-zA-Z]+)/);
  const cat = location.href.match(/catId=(\\d+)/);
  return {
    url: location.href.slice(0, 200),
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


def main() -> int:
    port = 9222
    target = cdp.open_tab(port, URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        ready = False
        while time.time() < deadline:
            try:
                ready = bool(session.evaluate(
                    "!!document.querySelector('a.recommand-cat')", timeout=12))
            except cdp.CdpError:
                time.sleep(2)
                continue
            if ready:
                break
            time.sleep(2)
        print("选择页就绪：", ready)

        # 1) 商品类型
        clicked = session.evaluate("""(() => {
          const map = {'现货': 'new_products', '加工定制': 'factory_products'};
          const value = map[%s];
          const input = document.querySelector(`input.ant-radio-input[value="${value}"]`);
          if (!input) return 'no-input';
          if (input.checked) return 'already';
          const label = input.closest('label') || input.parentElement;
          (label || input).click();
          return 'clicked';
        })()""" % json.dumps(PRODUCT_TYPE, ensure_ascii=False), timeout=15)
        print(f"商品类型「{PRODUCT_TYPE}」：{clicked}")
        time.sleep(1.5)

        # 2) 类目（优先常用类目，找不到就搜索）
        picked = session.evaluate("""(() => {
          const want = %s;
          const links = [...document.querySelectorAll('a.recommand-cat')];
          const hit = links.find(a => (a.textContent || '').trim() === want);
          if (hit) { hit.click(); return 'common'; }
          return 'not-found';
        })()""" % json.dumps(CATEGORY, ensure_ascii=False), timeout=15)
        print(f"类目「{CATEGORY}」：{picked}")
        time.sleep(2)

        print()
        print("=== 选完之后的页面 ===")
        print(json.dumps(session.evaluate(STATE, timeout=15), ensure_ascii=False, indent=2))

        # 3) 确认类目
        confirm = session.evaluate("""(() => {
          const btn = [...document.querySelectorAll('button')]
            .find(b => (b.textContent || '').replace(/\\s+/g, '').includes('确认类目'));
          if (!btn) return null;
          const r = btn.getBoundingClientRect();
          return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
                  text: (btn.textContent || '').replace(/\\s+/g, '')};
        })()""", timeout=15)
        print()
        print("确认类目按钮：", confirm)
        if not confirm:
            print("没找到确认按钮，停在这里")
            return 1
        session.click(confirm["x"], confirm["y"])

        deadline = time.time() + 60
        state: dict = {}
        while time.time() < deadline:
            time.sleep(3)
            try:
                state = session.evaluate(STATE, timeout=15) or {}
            except cdp.CdpError:
                continue
            if state.get("has_title_input") or state.get("error"):
                break

        print()
        print("=== 确认之后 ===")
        print(json.dumps(state, ensure_ascii=False, indent=2))
        shot = session.screenshot()
        (PROJECT_ROOT / "artifacts" / "new-draft-after-confirm.png").write_bytes(shot)
        print("截图：artifacts/new-draft-after-confirm.png")
        print()
        print("本次未填任何字段、未保存、未发布。")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

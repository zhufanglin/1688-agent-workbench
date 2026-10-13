"""诊断「确认类目继续完善」按钮的启用条件。

对比三种交互方式：JS click / 真实鼠标点击（Input.dispatchMouseEvent）。
只读为主，最多点到确认按钮本身。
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

BUTTON = """
(() => {
  const btn = [...document.querySelectorAll('button')]
    .find(b => (b.textContent || '').replace(/\\s+/g, '').includes('确认类目'));
  if (!btn) return null;
  const cs = getComputedStyle(btn);
  const r = btn.getBoundingClientRect();
  return {
    text: (btn.textContent || '').replace(/\\s+/g, ''),
    cls: String(btn.className || ''),
    disabled_attr: btn.hasAttribute('disabled'),
    disabled_prop: btn.disabled === true,
    aria_disabled: btn.getAttribute('aria-disabled'),
    color: cs.color, bg: cs.backgroundColor,
    x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
  };
})()
"""

SELECTION = """
(() => {
  const text = (document.body ? (document.body.innerText || '') : '').replace(/\\s+/g, ' ');
  const sel = text.match(/已选类目[:：]?([^ ]{0,40})/);
  const type = [...document.querySelectorAll('input.ant-radio-input')]
    .map(r => ({value: r.value, checked: r.checked}));
  const active = [...document.querySelectorAll('a.recommand-cat')]
    .filter(a => /active|selected|current/i.test(String(a.className || '')))
    .map(a => (a.textContent || '').trim());
  const third = [...document.querySelectorAll('li,span,a')]
    .filter(el => /对勾|check|selected|active/i.test(String(el.className || '')))
    .map(el => (el.textContent || '').replace(/\\s+/g, '').trim())
    .filter(t => t && t.length <= 8).slice(0, 6);
  return {selected_text: sel ? sel[1] : null, radios: type, active_common: active,
          marked_third: third};
})()
"""


def center(session, expression):
    return session.evaluate(
        "(() => { const el = %s; if (!el) return null;"
        " const r = el.getBoundingClientRect();"
        " return {x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)}; })()"
        % expression, timeout=15)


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

        print("=== 初始 ===")
        print("按钮：", json.dumps(session.evaluate(BUTTON, timeout=15), ensure_ascii=False))
        print("选择：", json.dumps(session.evaluate(SELECTION, timeout=15), ensure_ascii=False))

        # 用真实鼠标点「加工定制」
        box = center(session, """[...document.querySelectorAll('input.ant-radio-input')]
            .find(r => r.value === 'factory_products')
            .closest('label') || [...document.querySelectorAll('input.ant-radio-input')]
            .find(r => r.value === 'factory_products')""")
        print()
        print("真实鼠标点「加工定制」@", box)
        if box:
            session.click(box["x"], box["y"])
            time.sleep(2)
        print("按钮：", json.dumps(session.evaluate(BUTTON, timeout=15), ensure_ascii=False))

        # 用真实鼠标点常用类目「纸盒」
        box = center(session, """[...document.querySelectorAll('a.recommand-cat')]
            .find(a => (a.textContent || '').trim() === '纸盒')""")
        print()
        print("真实鼠标点常用类目「纸盒」@", box)
        if box:
            session.click(box["x"], box["y"])
            time.sleep(2.5)
        print("按钮：", json.dumps(session.evaluate(BUTTON, timeout=15), ensure_ascii=False))
        print("选择：", json.dumps(session.evaluate(SELECTION, timeout=15), ensure_ascii=False))

        shot = session.screenshot()
        (PROJECT_ROOT / "artifacts" / "new-select-after-real-click.png").write_bytes(shot)
        print("\n截图：artifacts/new-select-after-real-click.png")
        print("本次未点确认、未填字段、未保存。")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

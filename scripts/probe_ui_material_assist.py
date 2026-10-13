"""验证 01 面板上新增的三个控件真的渲染出来、并且真的按说的那样工作。

三件事都要证明，因为"代码里有"和"在浏览器里生效"是两回事：

  1. **类目是下拉，不是自由输入** —— 用户手打一串层级路径迟早打错一个词，
     而类目错了整套发布表单都跟着错。所以要确认：类目确实是个 `<select>`。
  2. **标题有 AI 两条路** —— 「AI 润色」和「看图帮我填」按钮在，且看图那条
     在没有照片时是禁用的（否则点了只会拿到一句报错）。
  3. **单价失焦自动补两位** —— 输入 `29.9` 离开后应变成 `29.90`。

第 3 点必须用 React 认的方式改值：直接赋 `input.value` 不会触发 React 的 onChange，
测出来的会是"没反应"，而那是**测试写错了**，不是功能坏了（这个坑踩过）。
正确做法是用原型上的 value setter 再派发 input 事件。

只读 + 一次失焦格式化，不提交任何东西。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_ui_material_assist.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

APP = "http://127.0.0.1:8131/#/listing"
HAS_PAGE = '!!document.querySelector(\'[data-od-id="listing-task-drafts"]\')'

CONTROLS = r"""
(() => {
  const byLabel = (text) => [...document.querySelectorAll('[aria-label]')]
    .find(el => el.getAttribute('aria-label') === text) || null;
  const buttonByText = (text) => [...document.querySelectorAll('button')]
    .find(b => (b.textContent || '').trim() === text) || null;
  const category = byLabel('商品类目');
  const price = byLabel('单价（两位小数）');
  const vision = buttonByText('看图帮我填');
  return {
    类目控件类型: category ? category.tagName : null,
    类目是下拉: category ? category.tagName === 'SELECT' : false,
    类目选项数: category ? category.options.length : null,
    类目第一项: category ? (category.options[0]?.textContent || '').slice(0, 40) : null,
    类目关键词框: !!byLabel('类目关键词'),
    查平台类目按钮: !!buttonByText('查平台类目'),
    标题框: !!byLabel('商品标题'),
    AI润色按钮: !!buttonByText('AI 润色'),
    看图按钮: !!vision,
    看图按钮是否禁用: vision ? vision.disabled : null,
    单价框: !!price,
    单价占位提示: price ? price.placeholder : null,
  };
})()
"""

# 价格格式化必须用**真实鼠标**验证：先用真实点击聚焦、真实键入、再点别处失焦。
#
# 别用 `dispatchEvent(new Event('blur'))` —— React 的 onBlur 挂在 `focusout` 上，
# 派发 `blur` 不会触发它。第一次就是这么测的，结论"没生效"，其实是**探针写错了**。
# 详情页那套老坑（"点了没反应"和"控件禁用"长得一样）在这儿同样成立：
# 测量手段本身出错时，看起来跟功能坏掉一模一样。
PRICE_VALUE = r"""
(() => {
  const input = [...document.querySelectorAll('[aria-label]')]
    .find(el => el.getAttribute('aria-label') === '单价（两位小数）');
  return input ? input.value : null;
})()
"""

TITLE_FINDER = ("(() => [...document.querySelectorAll('[aria-label]')]"
                ".find(el => el.getAttribute('aria-label') === '商品标题') || null)()")

PRICE_FINDER = ("(() => [...document.querySelectorAll('[aria-label]')]"
                ".find(el => el.getAttribute('aria-label') === '单价（两位小数）') || null)()")


def main() -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8) as raw:
            json.load(raw)
    except (OSError, ValueError) as error:
        print("连不上 Chrome 调试端口 9222：", error)
        return 2

    target = cdp.open_tab(9222, APP)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                if session.evaluate(HAS_PAGE):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1.0)
        else:
            print("45 秒内上架准备页没渲染出来")
            return 3

        # 01 面板默认是收起的，先展开
        for _ in range(20):
            opened = session.evaluate(
                "(() => { const b = document.getElementById('listing-upload-toggle');"
                " if (!b || b.getAttribute('aria-expanded') === 'true') return true;"
                " b.click(); return false; })()")
            if opened:
                break
            time.sleep(0.5)
        time.sleep(1.5)

        found = session.evaluate(CONTROLS) or {}
        print("=== 01 面板上的控件 ===")
        print(json.dumps(found, ensure_ascii=False, indent=2))

        print()
        print("=== 单价失焦自动补两位（真实鼠标：点进去 → 清空 → 敲 12.3 → 点别处）===")
        session.send("Page.bringToFront", timeout=8)
        time.sleep(0.6)
        price_box = cdp.element_center(session, PRICE_FINDER)
        session.click(price_box["x"], price_box["y"])
        time.sleep(0.4)
        # 先清空：上一次跑留下的值会让"输入前/输入后"分不清谁是谁。
        # 读一次空值也顺带证明我们读的确实是这个框，而不是别的输入框。
        # `type_text` 默认 clear=True（内部是 Ctrl+A → Backspace），传空串就是只清空。
        session.type_text("")
        time.sleep(0.4)
        empty = session.evaluate(PRICE_VALUE)
        session.type_text("12.3")
        time.sleep(0.4)
        typed = session.evaluate(PRICE_VALUE)
        title_box = cdp.element_center(session, TITLE_FINDER)
        session.click(title_box["x"], title_box["y"])   # 真实失焦
        time.sleep(0.8)
        after = session.evaluate(PRICE_VALUE)

        print(f"  清空后：        {empty!r}")
        print(f"  敲入 12.3 之后：{typed!r}")
        print(f"  失焦后：        {after!r}")
        print(f"  结论：{'通过' if after == '12.30' else '**没生效**'}")

        out = PROJECT_ROOT / "artifacts" / "ui-material-assist-probe.json"
        out.write_text(json.dumps({"controls": found, "price": {"typed": typed,
                                                               "after": after}},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        print()
        print(f"原始读数已写入 {out}")
        return 0
    finally:
        session.close()
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:9222/json/close/{target['id']}", timeout=8):
                pass
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())

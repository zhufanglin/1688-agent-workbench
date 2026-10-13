"""确认前端界面**真的把新控件渲染出来了**——不是只看打包产物里有那串字。

为什么要这一步：`src/` 里有代码 ≠ 构建产物里有 ≈ 用户点得到。
上一轮我以为界面没有上架这块，实际它有（`#/listing` → 上架准备 → 选一条资料任务）。
这个探针走完那条路，再去 DOM 里找「价格阶梯」和「买家保障发货时间」两个控件。

只读：打开页面、点一下任务卡（不执行任何填写），读完把页面关掉。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_ui_listing_controls.py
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

HAS_WORKSPACE = '!!document.querySelector(\'[data-od-id="listing-task-drafts"]\')'

TASK_CARDS = """
(() => [...document.querySelectorAll('[aria-label^="选择任务"]')]
  .map(el => el.getAttribute('aria-label')))()
"""

# 新控件在不在，以及它们的真实形态。
CONTROLS = r"""
(() => {
  const legend = [...document.querySelectorAll('legend')]
    .map(el => (el.textContent || '').trim());
  const select = document.querySelector('select[aria-label="买家保障发货时间"]');
  const tierQuantity = document.querySelector('[aria-label="阶梯 1 购买数量"]');
  const tierPrice = document.querySelector('[aria-label="阶梯 1 单价"]');
  const addTier = [...document.querySelectorAll('button')]
    .find(b => (b.textContent || '').trim() === '加一档');
  return {
    legends: legend,
    hasDeliverySelect: !!select,
    deliveryOptions: select ? [...select.options].map(o => o.value) : [],
    hasTierInputs: !!tierQuantity && !!tierPrice,
    tierPlaceholder: tierQuantity ? tierQuantity.placeholder : null,
    hasAddTierButton: !!addTier,
    overrideLabels: [...document.querySelectorAll('fieldset input')]
      .map(el => el.getAttribute('aria-label')).filter(Boolean).slice(0, 14),
  };
})()
"""


def main() -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8) as raw:
            ws = json.load(raw)["webSocketDebuggerUrl"]
    except (OSError, ValueError, KeyError) as error:
        print("连不上 Chrome 调试端口 9222：", error)
        return 2

    target = cdp.open_tab(9222, APP)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                if session.evaluate(HAS_WORKSPACE):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1.0)
        else:
            print("45 秒内上架准备页没渲染出来（可能被登录页挡住）")
            print("页面文本片段：", (session.evaluate("document.body.innerText") or "")[:200])
            return 3

        cards = session.evaluate(TASK_CARDS) or []
        print(f"这一页有 {len(cards)} 条资料任务：{cards[:3]}")
        if not cards:
            print("没有资料任务，执行器面板不会渲染 —— 无法在这个实例上验证界面。")
            return 4

        # 点第一条任务卡（只是选中，不会执行任何东西）。
        # 注意 `element_center` 的 finder 是**JS 表达式**，不是 CSS 选择器 ——
        # 它内部写的是 `const el = ({finder})`，直接塞选择器会报
        # `SyntaxError: Invalid left-hand side in assignment`（实测踩过）。
        literal = cards[0].replace("\\", "\\\\").replace('"', '\\"')
        box = cdp.element_center(session, f'document.querySelector(\'[aria-label="{literal}"]\')')
        session.click(box["x"], box["y"])
        deadline = time.time() + 30
        while time.time() < deadline:
            found = session.evaluate(CONTROLS) or {}
            if found.get("hasDeliverySelect"):
                break
            time.sleep(1.0)

        found = session.evaluate(CONTROLS) or {}
        print()
        print(json.dumps(found, ensure_ascii=False, indent=2))

        # 再点一下「加一档」，确认档位输入框真的会长出来 ——
        # 按钮在 ≠ 点了有用（这套代码里"点了没反应"已经骗过我一次）。
        ADD_TIER = ("(() => [...document.querySelectorAll('button')]"
                    ".find(b => (b.textContent || '').trim() === '加一档') || null)()")
        # 判"在不在"要包 `!!`：直接求值会返回 DOM 节点，`returnByValue` 序列化不了
        # （这条护栏刚写进 cdp.evaluate，我自己就先踩了一次，它把话说得很清楚）。
        if session.evaluate(f"(() => !!({ADD_TIER}))()"):
            box = cdp.element_center(session, ADD_TIER)
            session.click(box["x"], box["y"])
            time.sleep(1.0)
            after = session.evaluate(CONTROLS) or {}
            print()
            print("点「加一档」之后：",
                  json.dumps({key: after.get(key) for key in
                              ("hasTierInputs", "tierPlaceholder", "hasAddTierButton")},
                             ensure_ascii=False))
        else:
            print()
            print("没有「加一档」按钮（可能已达上限 10 档）")
        return 0
    finally:
        session.close()
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:9222/json/close/{target['id']}", timeout=8):
                pass
        except Exception:  # noqa: BLE001 - 关不掉不影响结论
            pass


if __name__ == "__main__":
    raise SystemExit(main())

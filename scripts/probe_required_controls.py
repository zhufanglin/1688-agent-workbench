"""摸清纸盒「现货」表单上两个**必填**控件的真实结构。

平台在保存时/重开草稿时会报：
    「是否进口」 不能为空
    第1行的发货时间为必填项
这两条是"草稿能存、但发不出去"的硬门槛 —— 所以必须知道它们长什么样、
取值范围是什么，而不是猜一个值填进去。

只读探针：点开下拉读选项，读完按 Escape 关掉，**不写任何字段、不保存**。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_required_controls.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

# 定位用 label 文本找那一行的下拉触发器（组件库不止一种，逐个兜底）。
FIND_TRIGGER = r"""
(() => {
  const wanted = %s;
  const norm = t => (t || '').replace(/\s+/g, '');
  // 先找"只含这段文字"的叶子节点：直接比较整块 textContent 会命中一堆祖先容器，
  // 顺着祖先往上找控件就会找到页面根上去（实测把整页都试了一遍还是没找到）。
  const leaves = [...document.querySelectorAll('label, span, div, td, th')]
    .filter(el => norm(el.textContent) === norm(wanted) && el.children.length <= 1);
  for (const label of leaves) {
    let scope = label;
    for (let i = 0; i < 6 && scope; i += 1) {
      scope = scope.parentElement;
      if (!scope) break;
      const select = scope.querySelector('.next-select, .ant-select, .next-input, input');
      if (select) {
        return {labelFound: true, labelTag: label.tagName,
                scopeCls: String(scope.className || '').slice(0, 60),
                selector: 'FOUND'};
      }
    }
  }
  // 找不到就如实报：把含这段文字的候选节点原样列出来，好判断它到底长什么样。
  const loose = [...document.querySelectorAll('*')]
    .filter(el => norm(el.textContent).includes(norm(wanted)) && el.children.length === 0)
    .slice(0, 5)
    .map(el => ({tag: el.tagName, cls: String(el.className || '').slice(0, 50),
                 text: norm(el.textContent).slice(0, 30)}));
  return {labelFound: false, loose};
})()
"""

# 这一项在页面上出现的位置（用于人工核对它到底属于哪个模块）。
LOCATE_TEXT = r"""
(() => {
  const wanted = %s;
  const norm = t => (t || '').replace(/\s+/g, '');
  const hits = [];
  for (const el of document.querySelectorAll('*')) {
    if (el.children.length) continue;
    if (!norm(el.textContent).includes(norm(wanted))) continue;
    let module = el;
    for (let i = 0; i < 12 && module; i += 1) {
      module = module.parentElement;
      if (!module) break;
      const cls = String(module.className || '');
      if (/module|section|block/i.test(cls)) break;
    }
    hits.push({
      tag: el.tagName,
      cls: String(el.className || '').slice(0, 50),
      text: (el.textContent || '').trim().slice(0, 40),
      moduleCls: module ? String(module.className || '').slice(0, 70) : null,
    });
    if (hits.length >= 8) break;
  }
  return hits;
})()
"""

# 打开的下拉里有哪些可选值。
READ_OPTIONS = r"""
(() => {
  const out = [];
  const pops = [...document.querySelectorAll(
    '.next-overlay-wrapper, .next-menu, .ant-select-dropdown, .next-select-menu')];
  for (const pop of pops) {
    const r = pop.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    for (const li of pop.querySelectorAll('li.next-menu-item, .next-select-menu-item, .ant-select-item')) {
      const text = (li.textContent || '').trim();
      if (text) out.push(text);
    }
    // 有的下拉是纯 input + 数字，不是菜单
    for (const input of pop.querySelectorAll('input')) {
      out.push('[输入框] placeholder=' + (input.placeholder || '') +
               ' type=' + (input.type || ''));
    }
  }
  return [...new Set(out)];
})()
"""

# 发货时间那一行的当前状态（第一行）。
DELIVERY_ROW = r"""
(() => {
  const tb = [...document.querySelectorAll('table')].find(tbl =>
    [...tbl.querySelectorAll('th')].some(th => (th.innerText || '').includes('发货时间')));
  if (!tb) return {found: false};
  const tr = tb.querySelector('tbody tr');
  if (!tr) return {found: true, row: null};
  const cells = [...tr.querySelectorAll('input')].map(el => ({
    placeholder: el.placeholder || '',
    value: el.value || '',
  }));
  const select = tr.querySelector('.next-select, .ant-select');
  const r = select ? select.getBoundingClientRect() : null;
  return {
    found: true,
    inputs: cells,
    current: select ? (select.innerText || '').replace(/\s+/g, '') : null,
    trigger: r && r.width ? {x: Math.round(r.x + Math.min(r.width / 2, 60)),
                            y: Math.round(r.y + r.height / 2)} : null,
  };
})()
"""


def press_escape(session) -> None:
    for kind in ("rawKeyDown", "keyUp"):
        session.send("Input.dispatchKeyEvent", {
            "type": kind, "key": "Escape", "code": "Escape",
            "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27})


def main() -> int:
    _target, session = cdp.pick_healthy_page(
        9222, "industry/publish.htm", "!!document.querySelector('#saveDraftButton')")
    session.auto_accept_dialogs()
    session.send("Page.bringToFront", timeout=8)
    time.sleep(1.0)
    print("地址：", (session.evaluate("location.href") or "")[:130])

    report: dict = {}

    for label in ("是否进口", "是否可进口", "进口"):
        print()
        print(f"=== 「{label}」 ===")
        hits = session.evaluate(LOCATE_TEXT % json.dumps(label), timeout=20) or []
        if not hits:
            print("  整页找不到这段文字")
            report[label] = {"found": False}
            continue
        print("  出现的位置：")
        for hit in hits:
            print(f"    <{hit['tag']}> cls={hit['cls']!r} 模块={hit['moduleCls']!r} 文本={hit['text']!r}")
        report[label] = {"found": True, "hits": hits}

    print()
    print("=== 发货时间第 1 行 ===")
    row = session.evaluate(DELIVERY_ROW, timeout=20) or {}
    print("  ", json.dumps(row, ensure_ascii=False))
    report["delivery_row"] = row
    # **必须滚动到视口再点**：这一行在页面靠下，直接拿 getBoundingClientRect 会得到
    # 一组负的 y（实测 y=-250），点下去打在导航栏上，表现成"下拉点不开、选项为空"，
    # 看起来像"这个控件没有选项"，其实是点在页面外面。
    finder = (
        "(() => { const tb = [...document.querySelectorAll('table')].find(t =>"
        " [...t.querySelectorAll('th')].some(h => (h.innerText || '').includes('发货时间')));"
        " if (!tb) return null; const tr = tb.querySelector('tbody tr');"
        " return tr ? tr.querySelector('.next-select, .ant-select') : null; })()")
    try:
        box = cdp.element_center(session, finder)
        print("  滚动后的可点坐标：", {k: box[k] for k in ("x", "y")})
        session.click(box["x"], box["y"])
        time.sleep(1.5)
        options = session.evaluate(READ_OPTIONS, timeout=20) or []
        print("  可选值：", options)
        report["delivery_options"] = options
        press_escape(session)
        time.sleep(0.8)
    except cdp.CdpError as error:
        print("  没定位到发货时间下拉：", error)

    out = PROJECT_ROOT / "artifacts" / "required-controls-probe.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"（没有写入任何字段、没有保存）原始读数已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

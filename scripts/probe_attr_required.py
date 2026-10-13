"""读清纸盒「现货」表单上类目属性的**必填标记**。

背景：那份 20 条的属性模板里 `required` 全是 false，可平台保存时明明报
`以下 * 属性为必填项`。模板是照着真实页面抄的，所以要么当初没抄到、
要么抄的时机不对（属性区还没渲染完）。这个探针只读不写：
把页面上每个属性的原始 label、星号节点、必填判定一起打出来，
好让人看得出"判定依据是什么"，而不是只给一个结论。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_attr_required.py [--draft <草稿号>]
    不给草稿号时直接读当前打开的那个 industry 表单页。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

# 每个属性块。`cat-prop-id` 是平台给的稳定编号。
# 星号节点在真实页面上不止一种形态，所以把候选都列出来、原样报回，
# 由调用方判断 —— 只给一个布尔值的话，判错了看不出错在哪。
READ_ATTRS = r"""
(() => {
  const namer = document.querySelector('.module-cat-namer');
  const nodes = [...document.querySelectorAll('.decorate-cat-prop')];
  return {
    category: namer ? (namer.innerText || '').trim().replace(/\s+/g, '') : null,
    count: nodes.length,
    items: nodes.map(item => {
      const labelWrap = item.querySelector('.nak-label');
      const labelEl = item.querySelector('.ind-label-span') || labelWrap;
      const star = labelWrap ? labelWrap.querySelector('em') : null;
      const picked = [...item.querySelectorAll('.next-select-values em')]
        .map(el => (el.textContent || '').trim()).filter(Boolean);
      const typed = [...item.querySelectorAll('input')]
        .map(el => el.value).filter(Boolean);
      return {
        id: item.getAttribute('cat-prop-id'),
        label: labelEl ? (labelEl.textContent || '').trim() : null,
        labelRaw: labelWrap ? (labelWrap.innerText || '').trim().replace(/\s+/g, ' ') : null,
        starText: star ? (star.textContent || '').trim() : null,
        starClass: star ? String(star.className) : null,
        classHint: String(item.className || ''),
        requiredByStar: !!star && (star.textContent || '').indexOf('*') >= 0,
        value: picked.length ? picked : typed,
      };
    }),
  };
})()
"""

# 页面自己报出来的校验信息 —— 平台的原文比我们的推断可信。
READ_ERRORS = r"""
(() => {
  const out = [];
  for (const el of document.querySelectorAll(
      '.next-form-item-help, .ant-form-item-explain, .error-tip, .next-message-content')) {
    const r = el.getBoundingClientRect();
    if (!r.width && !r.height) continue;
    const text = (el.innerText || '').trim();
    if (text) out.push(text);
  }
  return out;
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--draft", help="草稿号；不给就读当前打开的 industry 表单页")
    args = parser.parse_args()

    if args.draft:
        target = f"draftId={args.draft}"
    else:
        target = "industry/publish.htm"
    _target, session = cdp.pick_healthy_page(
        9222, target, "!!document.querySelector('#saveDraftButton')")
    session.auto_accept_dialogs()
    session.send("Page.bringToFront", timeout=8)
    print("地址：", (session.evaluate("location.href") or "")[:130])

    payload = session.evaluate(READ_ATTRS, timeout=30) or {}
    print()
    print(f"类目：{payload.get('category')}　　属性块：{payload.get('count')} 个")
    print()
    print(f"{'编号':>6}  {'必填':<4} {'星号':<6} {'值':<22} 标签原文")
    print("-" * 100)
    required_names = []
    for item in payload.get("items") or []:
        flag = "必填" if item.get("requiredByStar") else "选填"
        if item.get("requiredByStar"):
            required_names.append(item.get("label"))
        value = "、".join(item.get("value") or []) or "（空）"
        print(f"{item.get('id') or '?':>6}  {flag:<4} {str(item.get('starText')):<6} "
              f"{value[:22]:<22} {item.get('labelRaw')}")

    print()
    print(f"判为必填的 {len(required_names)} 条：{required_names}")
    print()
    print("=== 页面自己报的校验信息 ===")
    for line in session.evaluate(READ_ERRORS, timeout=20) or []:
        print("  -", line)

    out = PROJECT_ROOT / "artifacts" / "attr-required-probe.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"原始读数已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

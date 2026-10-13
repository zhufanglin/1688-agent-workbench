"""只读探查：把当前发布页上每个属性项的**编号 + 名称**读出来。

为什么要读名称：写入属性原来按**编号**（模板里的 894）去页面上找，
而模板是从另一张表单（新建商品）读来的 —— 编号跨表单不通用。
真正稳定的判据是**名称**（"工艺"这个名字在哪张表单上都叫工艺）。
这一段先看清：草稿页上到底有没有"工艺"这一项，以及它是什么控件。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222

READ = """
(() => {
  const label = (el) => {
    const holder = el.querySelector('.cat-prop-label, .prop-label, label');
    if (holder) return (holder.textContent || '').replace(/\\s+/g, '');
    const text = (el.textContent || '').replace(/\\s+/g, '');
    return text.slice(0, 12);
  };
  return [...document.querySelectorAll('.decorate-cat-prop')].map((el) => {
    const r = el.getBoundingClientRect();
    const select = el.querySelector('.next-select, .ant-select');
    const input = el.querySelector('input');
    return {
      id: el.getAttribute('cat-prop-id'),
      name: label(el),
      control: select ? 'select' : (input ? 'input' : 'other'),
      required: /\\*/.test((el.textContent || '').slice(0, 40)),
      visible: r.width > 0 && r.height > 0,
      current: (() => {
        const picked = el.querySelector(
          '.ant-select-selection-item, .next-select-values em');
        return picked ? (picked.innerText || '').trim().slice(0, 20) : '';
      })(),
    };
  });
})()
"""


def main() -> None:
    for target in cdp.list_targets(CDP_PORT):
        url = target.get("url", "")
        if target.get("type") != "page" or "draftId=" not in url:
            continue
        print("=" * 70)
        print("url:", url[:120])
        session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=30)
        try:
            for item in session.evaluate(READ):
                print(f"  {item['id']:>10} | {item['name']:<14} | {item['control']:<6}"
                      f" | 可见={item['visible']} | 值={item['current']}")
        except Exception as error:  # noqa: BLE001 - 探查脚本，报出来就行
            print("  探测失败:", error)
        session.close()


if __name__ == "__main__":
    main()

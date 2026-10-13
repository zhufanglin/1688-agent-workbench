"""打开草稿页并把属性项的「编号 + 名称」读出来（只读）。

现场已经没有可用的草稿页了（剩的那张是 `industry/publish.htm?draftId=`，
它缺 `catId` 参数，开出来就是"类目不能为空"）。这里自己开一张
`popular/publish.htm?draftId=` —— 执行器本来也是这么开的，而且**不关标签页**，
留着正好给下一次运行复用。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222
DRAFT_ID = "6aa91aade4b07904ac8c34b0"
URL = f"https://offer-new.1688.com/popular/publish.htm?draftId={DRAFT_ID}"

READ = r"""
(() => {
  const labelOf = (el) => {
    const holder = el.querySelector('.cat-prop-label, .prop-label, label');
    if (holder) return (holder.textContent || '').replace(/\s+/g, '');
    return (el.textContent || '').replace(/\s+/g, '').slice(0, 12);
  };
  return [...document.querySelectorAll('.decorate-cat-prop')].map((el) => {
    const select = el.querySelector('.next-select, .ant-select');
    const input = el.querySelector('input');
    const picked = el.querySelector('.ant-select-selection-item, .next-select-values em');
    return {
      id: el.getAttribute('cat-prop-id'),
      name: labelOf(el),
      control: select ? 'select' : (input ? 'input' : 'other'),
      current: picked ? (picked.innerText || '').trim().slice(0, 18) : '',
    };
  });
})()
"""


def main() -> None:
    target = cdp.open_tab(CDP_PORT, URL)
    debugger = target.get("webSocketDebuggerUrl")
    if not debugger:
        raise SystemExit("新开的页没有调试地址")
    session = cdp.CdpSession(debugger, timeout=25)

    deadline = time.time() + 60
    ready = False
    while time.time() < deadline:
        try:
            if session.evaluate(
                    "!!([...document.querySelectorAll('input,textarea')]"
                    ".find(el => (el.placeholder || '').includes('产品名称')))"):
                ready = True
                break
        except cdp.CdpError:
            pass
        time.sleep(1.0)
    print("表单就绪:", ready, "| 用时约", round(60 - (deadline - time.time())), "秒")
    if ready:
        for item in session.evaluate(READ):
            print(f"  {item['id']:>10} | {item['name']:<14} | {item['control']:<6}"
                  f" | 现值={item['current']}")
    session.close()


if __name__ == "__main__":
    main()

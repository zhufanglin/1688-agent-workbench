"""只读探查：属性控件（.decorate-cat-prop）在这张表单上到底存不存在。

背景：写入属性时报"页面上找不到「工艺」（编号 894），这张表单可能没有这项"，
但计划和模板都对（编号就是从这张表单的类目读出来的）。
要么是这一块**懒挂载**（要滚进视口/展开才出现），要么编号变了。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.listing_browser import cdp  # noqa: E402

CDP_PORT = 9222

COUNT = """
(() => {
  const props = [...document.querySelectorAll('.decorate-cat-prop')];
  return {
    total: props.length,
    ids: props.slice(0, 30).map(e => e.getAttribute('cat-prop-id')),
    visible: props.filter(e => {
      const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0;
    }).length,
    has_894: !!document.querySelector('.decorate-cat-prop[cat-prop-id="894"]'),
    has_5870: !!document.querySelector('.decorate-cat-prop[cat-prop-id="5870"]'),
  };
})()
"""


def main() -> None:
    targets = [
        t for t in cdp.list_targets(CDP_PORT)
        if t.get("type") == "page" and "publish.htm" in t.get("url", "")
    ]
    print("发布页数:", len(targets))
    for target in targets:
        session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=30)
        print("=" * 60)
        print("url:", target["url"][:100])
        print("滚动前:", session.evaluate(COUNT))

        print("-- 页面里含「属性」字样的区域")
        print(session.evaluate("""
(() => [...document.querySelectorAll('*')]
  .filter(e => {
    const t = (e.textContent || '').trim();
    return t && t.length < 16 && /属性/.test(t) && e.children.length === 0;
  })
  .slice(0, 10)
  .map(e => e.tagName + '|' + (e.textContent || '').trim() + '|'
            + String(e.className).slice(0, 40)))()
"""))

        print("-- 边滚边看")
        for ratio in (0.3, 0.5, 0.7, 0.9):
            session.evaluate(f"window.scrollTo(0, document.body.scrollHeight * {ratio}); true")
            time.sleep(1.5)
            print(f"   {int(ratio * 100)}%:", session.evaluate(COUNT))
        session.close()


if __name__ == "__main__":
    main()

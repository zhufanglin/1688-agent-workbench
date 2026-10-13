"""量一下参考页面的布局骨架（只读，不改任何东西）。

思路：在页面里找出**占位面积大的那些盒子**，按位置归成一栏一栏，
连它们的类名和开头文字一起报出来 —— 这样"参考它的布局"才有依据，而不是凭印象。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))

from app.services.listing_browser import cdp  # noqa: E402

URL = 'https://www.runninghub.ai/zh-cn/ai-detail/2027211316242423809'

PROBE = r"""
(() => {
  const vw = innerWidth, vh = innerHeight;
  const rows = [];
  document.querySelectorAll('body *').forEach((el) => {
    const r = el.getBoundingClientRect();
    const area = r.width * r.height;
    if (area < vw * vh * 0.05) return;              // 太小的不管
    if (r.width < 120 || r.height < 100) return;
    if (r.width > vw * 0.98 && r.height > vh * 0.9) return;  // 整页容器本身不算
    const text = (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 46);
    rows.push({
      x: Math.round(r.left), y: Math.round(r.top),
      w: Math.round(r.width), h: Math.round(r.height),
      cls: String(el.className || '').slice(0, 60),
      tag: el.tagName,
      text,
    });
  });
  // 按左边界聚类成"栏"
  rows.sort((a, b) => a.x - b.x || a.y - b.y);
  const columns = [];
  rows.forEach((row) => {
    const hit = columns.find((c) => Math.abs(c.x - row.x) < 40);
    if (hit) { hit.items.push(row); hit.right = Math.max(hit.right, row.x + row.w); }
    else columns.push({x: row.x, right: row.x + row.w, items: [row]});
  });
  return JSON.stringify({
    viewport: {vw, vh},
    columns: columns.map((c) => ({
      x: c.x, width: c.right - c.x,
      blocks: c.items.slice(0, 8).map((i) => `${i.tag}.${i.cls.replace(/\s+/g,'.')} [${i.w}x${i.h}] ${i.text}`),
    })),
  }, null, 1);
})()
"""


def main() -> None:
    tab = cdp.open_tab(9222, URL)
    session = cdp.CdpSession(tab['webSocketDebuggerUrl'], timeout=60)
    time.sleep(10)
    print('标题:', session.evaluate('document.title'))
    print(session.evaluate(PROBE))
    session.close()


if __name__ == '__main__':
    main()

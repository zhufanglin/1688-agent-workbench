"""只读盘点（第二段）：翻完相册列表的 3 页，读每个相册的「张数 + 日期 + 公开状态」。

接上一段：相册列表里**没有 2026 年创建的相册**，说明测试图进了已有相册。
要定位它，只能看张数异常的那个 —— 但先得有全量数据，不能凭猜。

**全程只读**：只点「下一页」这种纯导航，不碰删除/编辑/上传。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp                            # noqa: E402

CARDS = r"""
(() => {
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  // 相册卡片形如：「名字 (19) 2023-11-09 不公开」
  const re = /([^\s()]{2,26})\s*[（(]\s*(\d+)\s*[）)]\s*(\d{4}-\d{2}-\d{2})\s*(公开|不公开)?/g;
  const out = [];
  let m;
  while ((m = re.exec(txt))) out.push({name: m[1], count: Number(m[2]),
                                       date: m[3], pub: m[4] || ''});
  const page = txt.match(/(\d+)\s*\/\s*(\d+)\s*页/);
  const next = [...document.querySelectorAll('a,button,span')].find(
    el => /下一页/.test(el.innerText || ''));
  return JSON.stringify({
    albums: out,
    page: page ? page[0] : null,
    hasNext: !!next,
    total: (txt.match(/共有\s*(\d+)\s*个相册/) || [])[1] || null,
  });
})()
"""

NEXT = r"""
(() => {
  const next = [...document.querySelectorAll('a,button,span,li')].find(el => {
    const t = (el.innerText || '').trim();
    return t === '下一页' || t === '下一页 >' || t === '>'; });
  if (!next) return 'no-next';
  next.click();
  return 'clicked';
})()
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--pages", type=int, default=4)
    args = parser.parse_args()

    target = cdp.open_tab(args.port, "https://picman.1688.com/")
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=60.0)
    seen: dict[str, dict] = {}
    try:
        time.sleep(14)
        for page_no in range(1, args.pages + 1):
            data = json.loads(session.evaluate(CARDS))
            for album in data["albums"]:
                seen.setdefault(album["name"], album)
            print(f"  第 {page_no} 页：读到 {len(data['albums'])} 个，"
                  f"累计去重 {len(seen)}（共 {data['total']} 个相册）")
            if not data["hasNext"] or page_no == args.pages:
                break
            print(f"      → {session.evaluate(NEXT)}")
            time.sleep(8)

        rows = sorted(seen.values(), key=lambda a: -a["count"])
        print()
        print("  按张数排序（前 25）：")
        for album in rows[:25]:
            flag = "  ← 张数偏大" if album["count"] >= 40 else ""
            print(f"    {album['name']:24} {album['count']:>5} 张   "
                  f"{album['date']}  {album['pub']}{flag}")
        total = sum(a["count"] for a in rows)
        print()
        print(f"  已读相册 {len(rows)} 个，图片合计 {total} 张")
        print(f"  2026 年日期的相册: {[a['name'] for a in rows if a['date'] >= '2026'] or '（没有）'}")
    finally:
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.port}/json/close/{target['id']}", timeout=8).read()
        except Exception:                                            # noqa: BLE001
            pass
    print("\n  已关掉自己开的标签页（全程只读，未做任何删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

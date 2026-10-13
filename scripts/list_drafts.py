"""只读枚举 1688 草稿箱里的草稿（**绝不点删除**）。

    python scripts/list_drafts.py --cdp-port 19222 --out artifacts/drafts.json

为什么单独写一个：平台的草稿箱是 iframe 里的老页面，没有 API。
真要"清理草稿"（演示前清干净 / 删测试产物），第一步必须是**先看清有哪些** ——
而这一步和"删"是两件事，应该能在不碰删除按钮的前提下单独跑完。

三条安全约束写死在这里：
  1. **只读**：只读 DOM 文本与链接，不点击任何按钮。翻页也只点"下一页"这种纯导航。
  2. **草稿号从链接里取**（`fillProductInfo.htm?...offerDraftId=xxx`），
     不从标题推断 —— 标题会重复，草稿号不会。
  3. 分不清的宁可不输出：拿不到草稿号的行也照实列出来并标 `draft_id: null`，
     而不是丢掉（丢了会让人以为"就这么几条"）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

DRAFT_URL = "https://offer.1688.com/offer/draft_index.htm"

READ_PAGE = r"""
(() => {
  const rows = [...document.querySelectorAll('tr')].map(tr => {
    // 保留原始列序（含空列）——判据要用"列"，不能先过滤再用启发式猜
    const cells = [...tr.querySelectorAll('td')].map(td => (td.innerText || '').trim());
    const link = tr.querySelector('a[href*="offerDraftId="]');
    const id = link ? (link.getAttribute('href').match(/offerDraftId=([A-Za-z0-9]+)/) || [])[1] : null;
    return {cells, draftId: id || null};
  }).filter(r => r.cells.filter(Boolean).length >= 3);
  const pager = [...document.querySelectorAll('button,a,li')]
    .filter(el => /下一页|下页|next/i.test((el.innerText || '') + (el.className || '')))
    .map(el => ({tag: el.tagName, text: (el.innerText || '').trim().slice(0, 8),
                 disabled: el.disabled === true || /disabled/.test(el.className || '')}));
  const txt = (document.body ? document.body.innerText : '').replace(/\s+/g, ' ');
  const total = (txt.match(/共\s*(\d+)\s*[条个]/) || [])[1] || null;
  return JSON.stringify({rows, pager: pager.slice(0, 4), total,
                         bodyLen: txt.length, url: location.href.slice(0, 110)});
})()
"""

CLICK_NEXT = r"""
(() => {
  const el = [...document.querySelectorAll('button,a,li')].find(x =>
    /下一页|下页|next/i.test((x.innerText || '') + (x.className || ''))
    && x.disabled !== true && !/disabled/.test(x.className || ''));
  if (!el) return 'none';
  el.click();
  return 'clicked';
})()
"""


def parse_row(cells: list[str], draft_id: str | None) -> dict:
    """按列定位，不靠"哪个格子看着像标题"。

    列序（实测）：`[勾选框] 商品主图 | 标题 | 保存时间 | 质量星级 | 操作`。
    主图那格是 `Preview` 链接、操作那格是 `继续发布商品删 除` —— 这两格都"像标题"，
    第一版就是被 `Preview` 骗了（`len > 6` 的启发式选中了它，28 条标题全成了 Preview）。
    所以改成：**先找"保存时间"那一列，它的前一列就是标题**。
    判据落在结构上，页面上换文案也不影响。
    """
    saved_index = next((i for i, c in enumerate(cells)
                        if re.match(r"\d{4}-\d{2}-\d{2}", (c or "").strip())), None)
    if saved_index is not None and saved_index >= 1:
        title = (cells[saved_index - 1] or "").strip()
        saved = (cells[saved_index] or "").strip()
    else:  # 结构没认出来：照实留空，不硬猜一个"最长的格子"当标题
        title, saved = "", ""
    return {"title": title, "saved_at": saved, "draft_id": draft_id}


def main() -> int:
    parser = argparse.ArgumentParser(description="只读列出草稿箱")
    parser.add_argument("--cdp-port", type=int, default=19222)
    parser.add_argument("--out", default="artifacts/drafts.json")
    parser.add_argument("--pages", type=int, default=8, help="最多翻几页（保险丝）")
    parser.add_argument("--wait", type=float, default=14.0)
    args = parser.parse_args()

    target = cdp.open_tab(args.cdp_port, DRAFT_URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)
    collected: list[dict] = []
    seen: set[str] = set()
    page_no = 0
    try:
        import time
        time.sleep(args.wait)
        while page_no < args.pages:
            page_no += 1
            data = json.loads(session.evaluate(READ_PAGE))
            new = 0
            for row in data["rows"]:
                parsed = parse_row(row["cells"], row["draftId"])
                key = parsed["draft_id"] or f'{parsed["title"]}|{parsed["saved_at"]}'
                if key in seen:
                    continue
                seen.add(key)
                parsed["page"] = page_no
                collected.append(parsed)
                new += 1
            print(f"  第 {page_no} 页：读到 {len(data['rows'])} 行，新增 {new}"
                  f"（累计 {len(collected)}）  平台报总数={data.get('total')}")
            if new == 0:
                print("  没有新增，停止翻页。")
                break
            if not data["pager"]:
                print("  没找到可点的「下一页」，停止。")
                break
            if session.evaluate(CLICK_NEXT) != "clicked":
                print("  「下一页」不可点（已到末页），停止。")
                break
            time.sleep(9)
    finally:
        session.close()
        try:
            import urllib.request
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.cdp_port}/json/close/{target['id']}", timeout=8).read()
        except Exception:
            pass

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(collected, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print(f"  共 {len(collected)} 条，已写 {out}")
    print()
    for index, item in enumerate(collected, 1):
        print(f"  {index:>2}. [{item['saved_at']}] {item['title'][:40]:<42} {item['draft_id'] or '（取不到草稿号）'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""按**草稿号**删除草稿箱里的草稿 —— 每行单独删，绝不用"全选批量删"。

    # 先看要删什么（不删）
    python scripts/delete_drafts.py --ids 6aa979e4… 6aa9790d… 
    # 真删（显式加 --confirm）
    python scripts/delete_drafts.py --ids 6aa979e4… --confirm

为什么写成"一行一行删"而不是勾选批量删：
  这是**不可逆**动作，而且作用于用户真实的店铺。批量删只要有一处选择逻辑写错
  （比如"全选"框把没勾的也算进去、或者翻页后选择状态串了），就是一次连坐。
  逐行删的代价是慢一点，换来的是**每次只对一条负责**：
  点之前先核对该行的草稿号，点之后回读确认它真的消失了。

安全栏（都在代码里，不靠自觉）：
  * **必须显式给草稿号**；没有"删全部"这种入口。
  * 草稿号必须**能在当前页面上找到**才动手 —— 找不到就跳过并说明，
    不按标题模糊匹配（标题会重复）。
  * **单次上限 10 条**，超过就拒绝。分批删、每批完回读。
  * 不加 `--confirm` 只打印清单，不点任何东西。
  * 删完**重新枚举一遍**，把"应该没了但还在"的列出来 —— 不拿"我点过了"当结论。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

DRAFT_URL = "https://offer.1688.com/offer/draft_index.htm"
MAX_PER_RUN = 10

# 找出某一行并核对草稿号，然后点它自己的「删除」。**返回它到底点没点**。
FIND_AND_CLICK = r"""
((draftId) => {
  const rows = [...document.querySelectorAll('tr')];
  for (const tr of rows) {
    const link = tr.querySelector('a[href*="offerDraftId="]');
    if (!link) continue;
    const id = (link.getAttribute('href').match(/offerDraftId=([A-Za-z0-9]+)/) || [])[1];
    if (id !== draftId) continue;
    // 只在这个 tr 里找「删除」——不会碰到别的行
    const hit = [...tr.querySelectorAll('a,button,span')].find(el =>
      /^删\s*除$/.test((el.innerText || '').replace(/\s+/g, ' ').trim()) ||
      (el.innerText || '').replace(/\s+/g, '').trim() === '删除');
    if (!hit) return 'no-delete-control';
    hit.click();
    return 'clicked';
  }
  return 'row-not-found';
})
"""

ROW_TITLES = r"""
(() => [...document.querySelectorAll('tr')].map(tr => {
  const link = tr.querySelector('a[href*="offerDraftId="]');
  const id = link ? (link.getAttribute('href').match(/offerDraftId=([A-Za-z0-9]+)/) || [])[1] : null;
  if (!id) return null;
  const cells = [...tr.querySelectorAll('td')].map(td => (td.innerText || '').trim());
  const si = cells.findIndex(c => /^\d{4}-\d{2}-\d{2}/.test(c));
  return {draftId: id, title: si > 0 ? cells[si - 1] : '', saved: si >= 0 ? cells[si] : ''};
}).filter(Boolean))()
"""


def read_rows(session) -> dict[str, dict]:
    rows = session.evaluate(ROW_TITLES) or []
    return {row["draftId"]: row for row in rows}


def main() -> int:
    parser = argparse.ArgumentParser(description="按草稿号逐行删除（不可逆）")
    parser.add_argument("--ids", nargs="+", required=True, help="要删的草稿号")
    parser.add_argument("--confirm", action="store_true", help="不加只预演")
    parser.add_argument("--cdp-port", type=int, default=19222)
    parser.add_argument("--wait", type=float, default=14.0)
    args = parser.parse_args()

    targets = list(dict.fromkeys(args.ids))
    if len(targets) > MAX_PER_RUN:
        raise SystemExit(f"一次最多 {MAX_PER_RUN} 条（给了 {len(targets)}）—— 分批来")

    target = cdp.open_tab(args.cdp_port, DRAFT_URL)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)
    dialogs: list[str] = []
    session.on_event(lambda msg: dialogs.append(msg.get("method", ""))
                     if "Dialog" in (msg.get("method") or "") else None)
    deleted, skipped, leftovers = [], [], []
    try:
        time.sleep(args.wait)
        rows = read_rows(session)
        print(f"  当前页读到 {len(rows)} 条草稿")
        print()
        for draft_id in targets:
            row = rows.get(draft_id)
            if not row:
                skipped.append((draft_id, "当前页面上找不到这个草稿号"))
                print(f"  ⏭  {draft_id} 不在当前页 —— 跳过（不做标题模糊匹配）")
                continue
            print(f"  · {draft_id}  {row['title'][:34]}  [{row['saved']}]")
            if not args.confirm:
                print("      （预演，不点）")
                continue
            result = session.evaluate(f"({FIND_AND_CLICK})({json.dumps(draft_id)})")
            if result != "clicked":
                skipped.append((draft_id, f"没点到删除：{result}"))
                print(f"      ✗ 没点到：{result}")
                continue
            # 平台多半会弹一个确认框（confirm 或自绘弹层）。等它出现并确认。
            time.sleep(2.5)
            try:
                session.send("Page.handleJavaScriptDialog", {"accept": True}, timeout=6)
                print("      已确认原生对话框")
            except cdp.CdpError:
                # 没有原生框 → 试自绘弹层的"确定/确认删除"
                ok = session.evaluate(r"""
                (() => {
                  const el = [...document.querySelectorAll('button,a,span')].find(x =>
                    /^(确定|确认|确 定|删\s*除)$/.test((x.innerText || '').replace(/\s+/g, ' ').trim())
                    && x.getBoundingClientRect().width > 0);
                  if (!el) return 'no-dialog';
                  el.click(); return 'clicked';
                })()
                """)
                print(f"      自绘弹层：{ok}")
            time.sleep(3)
            deleted.append(draft_id)
        if args.confirm and deleted:
            print()
            print("  ==== 回读核对（不拿“我点过了”当结论）====")
            session.send("Page.reload", {}, timeout=10)
            time.sleep(args.wait)
            after = read_rows(session)
            for draft_id in deleted:
                if draft_id in after:
                    leftovers.append(draft_id)
                    print(f"  ❌ {draft_id} 仍然在草稿箱里")
                else:
                    print(f"  ✓ {draft_id} 已不在草稿箱")
    finally:
        session.on_event(None)
        session.close()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{args.cdp_port}/json/close/{target['id']}", timeout=8).read()
        except Exception:
            pass

    print()
    print(f"  删除 {len(deleted)} 条；跳过 {len(skipped)} 条；回读后仍在 {len(leftovers)} 条")
    for draft_id, why in skipped:
        print(f"    跳过 {draft_id}：{why}")
    if leftovers:
        print("  ⚠ 有删不掉的，需要人工看一眼（多半是弹层形态和预期不同）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

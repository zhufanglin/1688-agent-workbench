"""把批量跑出来的回执，汇总成**给人看的一页成果清单**（Markdown + HTML）。

    python scripts/build_batch_report.py --dir artifacts/batch --out artifacts/batch/report

为什么要单独做这一步：`batch-summary.json` 是给程序看的（一行一条状态），
`*-receipt.json` 是给排障看的（几十个字段 + 步骤级明细）。演示时需要的第三个东西：
**一页能一眼看完"这批到底成了什么、还缺什么"**。

三条口径写死在这里，别在下游再算一遍：

  1. **只认回执里的字段**，不根据文件名或我的记忆推断。草稿号取 `created_draft_id`
     或 `draft_id`，**两个都没有就是没成**（不能因为"状态是 PASSED"就以为有草稿号）。
  2. **`published` 必须显式展示成 False**。这套系统的红线是"只写草稿"，
     一页清单上如果看不到这一列，看的人就没法确认它没发布。
  3. **每人待给的项要按"条数"聚合**，不是每条列一遍 —— 否则会误以为是个别问题，
     实际是**结构性缺值**（这批全是价格/件重尺/发货时间三件事）。
"""
from __future__ import annotations

import argparse
import html
import json
from collections import Counter
from pathlib import Path

STATUS_LABEL = {
    "PASSED": "通过",
    "PARTIAL": "部分完成",
    "FAILED": "失败",
    "ABORT": "未执行",
    "BUILD_FAILED": "请求组不出来",
    "NEEDS_HUMAN": "需人工（风控）",
    "RUNNING": "进行中",
}


def load(receipt_path: Path) -> dict:
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    request_path = receipt_path.with_name(receipt_path.name.replace("-receipt.json", "-request.json"))
    request = None
    if request_path.exists():
        try:
            request = json.loads(request_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            request = None
    return {"receipt": receipt, "request": request, "file": receipt_path.name}


def row_of(item: dict) -> dict:
    receipt = item["receipt"]
    sheet = ((item.get("request") or {}).get("sheet") or {})
    write = sheet.get("will_write") or {}

    steps = receipt.get("steps") or []
    counts = Counter(step.get("status") for step in steps)
    draft_id = receipt.get("created_draft_id") or receipt.get("draft_id") or ""

    tiers = write.get("price_tiers") or []
    tier_text = " / ".join(
        f"{t.get('quantity')}→{t.get('price')}" for t in tiers if isinstance(t, dict)) or "（无）"

    return {
        "name": item["file"].split("-receipt.json")[0],
        "status": receipt.get("status") or "?",
        "status_label": STATUS_LABEL.get(receipt.get("status") or "", receipt.get("status") or "?"),
        "draft_id": draft_id,
        "saved": bool(receipt.get("platform_saved")),
        "published": bool(receipt.get("published")),
        "title": receipt.get("title_readback") or write.get("title") or "",
        "category": write.get("platform_category") or "",
        "tiers": tier_text,
        "stock": write.get("stock"),
        "main_count": len(sheet.get("main_images") or []),
        "detail_count": len(sheet.get("detail_images") or []),
        "steps_passed": counts.get("passed", 0),
        "steps_blocked": counts.get("blocked", 0),
        "steps_failed": counts.get("failed", 0),
        "steps_skipped": counts.get("skipped", 0),
        "manual": [f"{e.get('state')}:{e.get('label')}" for e in (receipt.get("manual_checklist") or [])],
        "notes": [n for n in (sheet.get("notes") or []) if "指定" in n or "覆盖" in n],
        "detail": receipt.get("detail") or "",
    }


def to_markdown(rows: list[dict], generated: str) -> str:
    total = len(rows)
    passed = sum(1 for r in rows if r["status"] == "PASSED")
    saved = sum(1 for r in rows if r["saved"])
    published = sum(1 for r in rows if r["published"])
    drafts = [r["draft_id"] for r in rows if r["draft_id"]]

    out = [f"# 批量上架成果清单\n", f"生成时间：{generated}\n"]
    out.append(f"- 共 **{total}** 条，其中状态 PASSED **{passed}** 条")
    out.append(f"- 在平台上**已保存草稿 {saved}** 条，**已发布 {published}** 条"
               f"（这个数必须是 0）")
    out.append(f"- 拿到草稿号 {len(drafts)} 个\n")
    out.append("| # | 商品 | 状态 | 草稿号 | 已保存 | 已发布 | 标题 | 主图 | 详情图 | 步骤(p/b/f/s) |")
    out.append("|---|---|---|---|---|---|---|---|---|---|")
    for index, row in enumerate(rows, 1):
        out.append(
            f"| {index} | {row['name'][:28]} | {row['status_label']} | "
            f"`{row['draft_id'] or '—'}` | {'是' if row['saved'] else '否'} | "
            f"{'**是**' if row['published'] else '否'} | {row['title']} | "
            f"{row['main_count']} | {row['detail_count']} | "
            f"{row['steps_passed']}/{row['steps_blocked']}/{row['steps_failed']}/{row['steps_skipped']} |")

    missing = Counter()
    for row in rows:
        for entry in row["manual"]:
            missing[entry.split(":", 1)[-1].split("：", 1)[0]] += 1
    if missing:
        out.append("\n## 每条都缺、要人来给的（按条数聚合）\n")
        out.append("| 事项 | 多少条需要 |")
        out.append("|---|---|")
        for label, count in missing.most_common():
            out.append(f"| {label} | {count} |")

    reasons = [r for r in rows if r["status"] not in ("PASSED", "PARTIAL")]
    if reasons:
        out.append("\n## 没成的（和原因）\n")
        for row in reasons:
            out.append(f"- **{row['name']}**：{row['status_label']}")
    return "\n".join(out) + "\n"


def to_html(rows: list[dict], generated: str) -> str:
    total = len(rows)
    passed = sum(1 for r in rows if r["status"] == "PASSED")
    saved = sum(1 for r in rows if r["saved"])
    published = sum(1 for r in rows if r["published"])
    missing = Counter()
    for row in rows:
        for entry in row["manual"]:
            missing[entry.split(":", 1)[-1].split("：", 1)[0]] += 1

    def esc(text: object) -> str:
        return html.escape(str(text if text is not None else ""))

    body = []
    for index, row in enumerate(rows, 1):
        ok = row["status"] == "PASSED"
        body.append(
            "<tr>"
            f"<td class='num'>{index}</td>"
            f"<td class='name'>{esc(row['name'][:30])}</td>"
            f"<td class='{'ok' if ok else 'warn'}'>{esc(row['status_label'])}</td>"
            f"<td class='mono'>{esc(row['draft_id'] or '—')}</td>"
            f"<td>{'是' if row['saved'] else '否'}</td>"
            f"<td class='{'no' if row['published'] else 'ok'}'>"
            f"{'是' if row['published'] else '否'}</td>"
            f"<td class='title'>{esc(row['title'])}</td>"
            f"<td class='num'>{row['main_count']}</td>"
            f"<td class='num'>{row['detail_count']}</td>"
            "</tr>")

    missing_rows = "".join(
        f"<tr><td>{esc(label)}</td><td class='num'>{count} 条</td></tr>"
        for label, count in missing.most_common())

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>批量上架成果清单</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         margin: 32px; color: #262626; }}
  h1 {{ font-size: 20px; font-weight: 500; margin: 0 0 4px; }}
  .sub {{ color: #8c8c8c; font-size: 12px; margin-bottom: 20px; }}
  .cards {{ display: flex; gap: 12px; margin-bottom: 24px; flex-wrap: wrap; }}
  .card {{ border: 1px solid #e8e8e8; border-radius: 10px; padding: 12px 18px; min-width: 120px; }}
  .card b {{ display: block; font-size: 24px; font-weight: 500; }}
  .card span {{ font-size: 12px; color: #8c8c8c; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th, td {{ border-bottom: 1px solid #f0f0f0; padding: 7px 8px; text-align: left;
            vertical-align: top; }}
  th {{ background: #fafafa; font-weight: 500; font-size: 12px; color: #595959; }}
  td.num, th.num {{ text-align: right; width: 44px; }}
  td.name {{ width: 200px; }}
  td.title {{ color: #595959; }}
  td.mono {{ font-family: ui-monospace, Consolas, monospace; font-size: 12px; }}
  td.ok {{ color: #0f6e56; }} td.warn {{ color: #854f0b; }} td.no {{ color: #a32d2d; }}
  h2 {{ font-size: 15px; font-weight: 500; margin: 28px 0 10px; }}
  .note {{ font-size: 12px; color: #8c8c8c; line-height: 1.7; }}
</style></head><body>
<h1>批量上架成果清单</h1>
<div class="sub">生成时间 {esc(generated)}</div>
<div class="cards">
  <div class="card"><b>{total}</b><span>条商品</span></div>
  <div class="card"><b>{passed}</b><span>状态通过</span></div>
  <div class="card"><b>{saved}</b><span>平台已存草稿</span></div>
  <div class="card"><b>{published}</b><span>已发布（必须为 0）</span></div>
</div>
<table>
<thead><tr><th class="num">#</th><th>商品</th><th>状态</th><th>草稿号</th>
<th>已保存</th><th>已发布</th><th>标题</th><th class="num">主图</th><th class="num">详情图</th></tr></thead>
<tbody>{''.join(body)}</tbody></table>
<h2>每条都缺、要人来给的</h2>
<table><thead><tr><th>事项</th><th class="num">需要</th></tr></thead>
<tbody>{missing_rows}</tbody></table>
<div class="note">
  价格是 <strong>显式占位值 9999.00</strong>，发布前必须换成真价。<br>
  件重尺在清单里是空的，执行器 <strong>没有替它编数字</strong>，一律记成「待给值」。<br>
  发货时间 / 发货地址 / 首张主图比例：草稿态平台不保存前两项，且是商家的承诺 —— 只能人来定。
</div>
</body></html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="批量回执 → 一页成果清单")
    parser.add_argument("--dir", default="artifacts/batch")
    parser.add_argument("--out", default="artifacts/batch/report")
    parser.add_argument("--generated", default="")
    parser.add_argument("--pattern", default="*-receipt.json",
                        help="只收哪些回执（glob）。目录里常混着历史几批，\n"
                             "默认全收；要只看本次就传 \"[0-9][0-9]-*-receipt.json\"")
    args = parser.parse_args()

    directory = Path(args.dir)
    paths = sorted(directory.glob(args.pattern))
    items = [load(p) for p in paths]
    if not items:
        total = len(list(directory.glob("*-receipt.json")))
        raise SystemExit(f"{directory} 里没有匹配 {args.pattern} 的回执"
                         f"（目录里一共有 {total} 份）")

    rows = [row_of(item) for item in items]
    generated = args.generated or __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    md = out.with_suffix(".md")
    page = out.with_suffix(".html")
    md.write_text(to_markdown(rows, generated), encoding="utf-8")
    page.write_text(to_html(rows, generated), encoding="utf-8")

    passed = sum(1 for r in rows if r["status"] == "PASSED")
    saved = sum(1 for r in rows if r["saved"])
    published = sum(1 for r in rows if r["published"])
    print(f"  读了 {len(rows)} 份回执：PASSED {passed}，已存草稿 {saved}，已发布 {published}")
    print(f"  已写 {md}")
    print(f"  已写 {page}")
    if published:
        print("  ⚠ 有已发布的行！这套系统只该写草稿，去查。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""给草稿箱里的每条草稿**找出处**：是本系统的产物，还是别处来的。

    python scripts/classify_drafts.py --drafts artifacts/drafts.json --artifacts artifacts

为什么要"找出处"而不是按标题猜：草稿标题里既有"自动化测试"这种明显的，
也有看不出差别的；**按标题猜会误删用户自己的东西**。
判据应该落在证据上：**本系统每次执行都会把新草稿号写进回执**
（`created_draft_id` / `draft_id`），拿这些号去比对即可。

判定只有三种，都对得起证据：
  * `system`   —— 在某个回执/申请文件里出现过，并且能说出是哪个文件
  * `unknown`  —— 没出现过。**默认按"不是我们的"对待**（宁可留着，不要误删）
  * `orphan`   —— 本系统创建过、但草稿箱里已经没有了（说明被删过，或草稿号记错了）
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

DRAFT_KEYS = ("created_draft_id", "draft_id", "target_draft_id", "offerDraftId")


def collect_evidence(root: Path) -> dict[str, list[str]]:
    """扫产物目录，把"本系统创建过哪些草稿号"连出处一起收出来。"""
    evidence: dict[str, list[str]] = {}
    for path in sorted(root.rglob("*.json")):
        if path.name in ("drafts.json", "batch-summary.json"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in DRAFT_KEYS and isinstance(value, str) and len(value) >= 16:
                        evidence.setdefault(value, []).append(str(path.relative_to(root)))
                    elif isinstance(value, (dict, list)):
                        stack.append(value)
            elif isinstance(node, list):
                stack.extend(node)
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description="给草稿箱里的草稿找出处")
    parser.add_argument("--drafts", default="artifacts/drafts.json")
    parser.add_argument("--artifacts", default="artifacts")
    parser.add_argument("--out", default="artifacts/drafts-classified.md")
    args = parser.parse_args()

    drafts = json.loads(Path(args.drafts).read_text(encoding="utf-8"))
    evidence = collect_evidence(Path(args.artifacts))

    seen_ids = set()
    for item in drafts:
        draft_id = item.get("draft_id") or ""
        seen_ids.add(draft_id)
        sources = evidence.get(draft_id) or []
        item["verdict"] = "system" if sources else "unknown"
        item["evidence"] = sorted(set(sources))[:3]

    orphans = [d for d in evidence if d not in seen_ids]

    system = [d for d in drafts if d["verdict"] == "system"]
    unknown = [d for d in drafts if d["verdict"] == "unknown"]

    lines = ["# 草稿箱出处核对", ""]
    lines.append(f"- 草稿箱里共 **{len(drafts)}** 条")
    lines.append(f"- 其中**本系统创建的**：**{len(system)}** 条（每条的草稿号都能在回执里找到）")
    lines.append(f"- 出处不明的：**{len(unknown)}** 条（**默认不动它们**）")
    if orphans:
        lines.append(f"- 本系统记过、但草稿箱里已不在的：{len(orphans)} 个（可能被删过）")
    lines.append("")

    for label, group in (("本系统创建的（可考虑清理）", system),
                         ("出处不明（默认保留）", unknown)):
        lines.append(f"## {label} —— {len(group)} 条")
        lines.append("")
        lines.append("| # | 保存时间 | 标题 | 草稿号 | 出处 |")
        lines.append("|---|---|---|---|---|")
        for index, item in enumerate(group, 1):
            src = "、".join(item["evidence"]) if item["evidence"] else "—"
            lines.append(f"| {index} | {item['saved_at']} | {item['title'] or '（无标题）'} | "
                         f"`{item['draft_id'] or '—'}` | {src} |")
        lines.append("")

    if orphans:
        lines.append("## 记过但已不在草稿箱的草稿号")
        lines.append("")
        for draft_id in orphans:
            lines.append(f"- `{draft_id}`（出处：{'、'.join(sorted(set(evidence[draft_id]))[:2])}）")

    out = Path(args.out)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"  草稿箱 {len(drafts)} 条：本系统 {len(system)} 条，出处不明 {len(unknown)} 条")
    if orphans:
        print(f"  记过但已不在草稿箱的：{len(orphans)} 个")
    print(f"  已写 {out}")
    print()
    print("  出处不明的那几条（默认保留，请人工确认）：")
    for item in unknown:
        print(f"    [{item['saved_at']}] {item['title'] or '（无标题）'}  {item['draft_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

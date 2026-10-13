"""拿一个真实文件夹跑一遍 folder_intake，打印它读出了什么。

    python scripts/intake_probe.py "D:\\某个商品文件夹" --json out.json

这个脚本只读文件夹，不写回、不上架、不调模型。它的用途是：
在把解析器接进工作台之前，先用真实数据确认「它读懂了」。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.folder_intake import build_plan  # noqa: E402
from app.services.folder_intake.report import render_html  # noqa: E402


def render(plan) -> str:
    lines: list[str] = []
    lines.append('=' * 68)
    lines.append(f'文件夹：{plan.root}')
    lines.append(f'参数表：{plan.workbook_name or "（没找到）"}')
    lines.append(f'图片总数：{plan.scanned_files}')
    lines.append(f'参数表品类：{len(plan.categories)} 个')
    lines.append(f'商品候选：{len(plan.candidates)} 个')
    if plan.skipped_files:
        lines.append(f'读不了的图片：{len(plan.skipped_files)} 张')
    lines.append('=' * 68)

    lines.append('')
    lines.append('【参数表读到的品类】')
    for row in plan.categories:
        lines.append(
            f'  行{row.row_number:>3}  {row.major:<6} {row.name:<12} '
            f'起订量 {row.minimum_order if row.minimum_order is not None else "?":<6} '
            f'工艺 {"、".join(row.crafts) or "（空）"}')

    lines.append('')
    lines.append('【商品候选】')
    for index, candidate in enumerate(plan.candidates, 1):
        flag = '需确认' if candidate.questions else '就绪  '
        lines.append(
            f'  {index}. [{flag}] {candidate.display_name}'
            f'  →  {candidate.match.row.display if candidate.match.row else "品类未定"}'
            f'（{candidate.match.confidence}）')
        lines.append(
            f'       主图 {len(candidate.main_sets)} 套 / {candidate.main_image_count} 张'
            f'　详情页 {len(candidate.detail_groups)} 组 / {candidate.detail_image_count} 张'
            f'　起订量 {candidate.minimum_order if candidate.minimum_order is not None else "?"}')
        for group in candidate.main_sets:
            lines.append(f'       · 主图组 {group.folder}  {group.count} 张  {group.sizes}')
        for group in candidate.detail_groups:
            order = f'  屏序 {group.sequence[0]}→{group.sequence[-1]}' if group.sequence else ''
            lines.append(f'       · 详情页 {group.folder}  {group.count} 张  {group.sizes}{order}')
        for note in candidate.notes:
            lines.append(f'       ! 目录备注：{note}')
        for question in candidate.questions:
            lines.append(f'       ? {question}')

    if plan.loose_groups:
        lines.append('')
        lines.append('【挂不上归属的素材】')
        for group in plan.loose_groups:
            lines.append(f'  · {group.folder}  {group.count} 张  {group.sizes}  role={group.role}')

    if plan.questions:
        lines.append('')
        lines.append('【整体待确认】')
        for question in plan.questions:
            lines.append(f'  ? {question}')

    return '\n'.join(lines)


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='跑一遍文件夹摄入解析')
    parser.add_argument('folder', help='要解析的文件夹路径')
    parser.add_argument('--json', dest='json_path', help='把完整结果写成 JSON')
    parser.add_argument('--html', dest='html_path', help='把方案渲染成可读的 HTML')
    args = parser.parse_args()

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f'不是目录：{folder}', file=sys.stderr)
        return 2

    plan = build_plan(folder)
    print(render(plan))

    if args.json_path:
        payload = asdict(plan)
        Path(args.json_path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\nJSON 已写入 {args.json_path}')

    if args.html_path:
        Path(args.html_path).write_text(render_html(plan), encoding='utf-8')
        print(f'HTML 已写入 {args.html_path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

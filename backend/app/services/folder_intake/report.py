"""把一份 IntakePlan 渲染成可读的上架方案页。

这是「用户确认」环节看到的东西，所以目标是：让人在三十秒内知道
「它读出了几个商品、哪些能直接干、哪些卡住了、卡在哪」。

因此顺序是反的 —— 先摆问题再摆成绩。用户关心的是"哪里要我拍板"，
不是"你扫了多少张图"。但概览里的数字仍然要给，因为那是判断可信度的依据。
"""

from __future__ import annotations

import html
from pathlib import Path

from .models import CONFIDENCE_EXACT, IntakePlan, ListingCandidate

CSS = """
*{box-sizing:border-box}
body{margin:0;padding:32px 20px;background:#f5f6f8;color:#1b2430;
  font:14px/1.6 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto}
h1{font-size:20px;font-weight:600;margin:0 0 4px}
.sub{color:#68737f;font-size:13px;margin-bottom:24px}
.stats{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:24px}
.stat{flex:1 1 130px;background:#fff;border:1px solid #e2e6ea;border-radius:10px;padding:14px 16px}
.stat b{display:block;font-size:24px;font-weight:600;line-height:1.2}
.stat span{color:#68737f;font-size:12px}
.stat.warn b{color:#a35b00}
.stat.ok b{color:#1c6b45}
h2{font-size:15px;font-weight:600;margin:32px 0 12px;padding-bottom:8px;
  border-bottom:1px solid #e2e6ea}
.card{background:#fff;border:1px solid #e2e6ea;border-radius:12px;
  padding:18px 20px;margin-bottom:14px}
.card.needs{border-left:3px solid #e0a03a}
.card.ready{border-left:3px solid #3f9c72}
.card h3{font-size:15px;font-weight:600;margin:0;display:inline-block}
.head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.idx{width:24px;height:24px;border-radius:6px;background:#eef1f4;color:#68737f;
  display:grid;place-items:center;font-size:12px;font-weight:600;flex:0 0 auto}
.badge{font-size:11px;padding:2px 9px;border-radius:20px;font-weight:500}
.badge-ok{background:#e6f4ed;color:#1c6b45}
.badge-warn{background:#fdf1de;color:#a35b00}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
  gap:10px 20px;margin:0 0 14px}
.facts div{min-width:0}
.facts dt{color:#68737f;font-size:12px;margin:0}
.facts dd{margin:1px 0 0;font-weight:500;overflow-wrap:anywhere}
.conf{font-size:11px;font-weight:400;color:#68737f;margin-left:6px}
.conf.exact{color:#1c6b45}
.assets{font-size:13px;margin:0 0 6px}
.assets .tag{color:#68737f;margin-right:8px}
.assets code{background:#f5f6f8;border-radius:4px;padding:1px 6px;
  font:12px/1.5 ui-monospace,Consolas,monospace;overflow-wrap:anywhere}
.assets .dim{color:#8a949e;font-size:12px;margin-left:6px}
ul.tight{margin:6px 0 0;padding-left:0;list-style:none}
ul.tight li{padding:5px 0 5px 16px;position:relative;font-size:13px;
  border-top:1px solid #f0f2f4;overflow-wrap:anywhere}
ul.tight li:first-child{border-top:none}
ul.tight li::before{content:"";position:absolute;left:2px;top:14px;
  width:4px;height:4px;border-radius:50%;background:#c8ced4}
.asks{margin-top:12px;background:#fffbf3;border:1px solid #f2e2c4;
  border-radius:8px;padding:10px 14px}
.asks h4{margin:0 0 4px;font-size:12px;font-weight:600;color:#a35b00}
.asks ul.tight li{border-top-color:#f2e6d0}
.asks ul.tight li::before{background:#e0a03a}
.asks ul.tight li{padding-left:16px}
.notes{margin-top:10px;font-size:12px;color:#68737f}
.notes code{background:#f5f6f8;border-radius:4px;padding:1px 5px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e6ea;
  border-radius:10px;overflow:hidden;font-size:13px}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid #f0f2f4}
th{background:#fafbfc;color:#68737f;font-weight:500;font-size:12px}
tr:last-child td{border-bottom:none}
td.num{font-variant-numeric:tabular-nums}
.yes{color:#1c6b45}
.no{color:#a35b00}
details{margin-top:8px}
summary{cursor:pointer;color:#68737f;font-size:12px}
footer{margin-top:32px;color:#8a949e;font-size:12px;text-align:center}
"""


def _esc(text) -> str:
    return html.escape(str(text if text is not None else ''))


def _badge(candidate: ListingCandidate) -> str:
    if candidate.questions:
        return '<span class="badge badge-warn">需确认</span>'
    return '<span class="badge badge-ok">就绪</span>'


def _facts(candidate: ListingCandidate) -> str:
    match = candidate.match
    if match.row is None:
        category = '<span style="color:#a35b00">品类未定</span>'
    else:
        tone = 'exact' if match.confidence == CONFIDENCE_EXACT else ''
        category = (
            f'{_esc(match.row.display)}'
            f'<span class="conf {tone}">{_esc(match.confidence)}</span>')
    crafts = '、'.join(candidate.crafts) if candidate.crafts else '参数表未填'
    moq = f'{candidate.minimum_order} PCS' if candidate.minimum_order is not None else '待定'
    items = [
        ('品类', category),
        ('起订量', moq),
        ('工艺', crafts),
        ('素材来源', _esc(candidate.source_folder or '（根目录）')),
    ]
    return '<dl class="facts">' + ''.join(
        f'<div><dt>{_esc(key)}</dt><dd>{value}</dd></div>' for key, value in items) + '</dl>'


def _group_line(group, show_sequence: bool) -> str:
    detail = f'<code>{_esc(group.folder)}</code><span class="dim">{group.count} 张 · {group.sizes}</span>'
    if show_sequence and group.sequence:
        detail += f'<span class="dim">屏序 {group.sequence[0]} → {group.sequence[-1]}</span>'
    return f'<li>{detail}</li>'


def _assets(candidate: ListingCandidate) -> str:
    blocks = []
    main_rows = ''.join(_group_line(group, False) for group in candidate.main_sets)
    blocks.append(
        f'<div class="assets"><span class="tag">主图 {len(candidate.main_sets)} 套 / '
        f'{candidate.main_image_count} 张</span><ul class="tight">{main_rows}</ul></div>')
    if candidate.detail_groups:
        detail_rows = ''.join(_group_line(group, True) for group in candidate.detail_groups)
        blocks.append(
            f'<div class="assets"><span class="tag">详情页 {len(candidate.detail_groups)} 组 / '
            f'{candidate.detail_image_count} 张</span><ul class="tight">{detail_rows}</ul></div>')
    else:
        blocks.append('<div class="assets"><span class="tag">详情页</span>'
                      '<span style="color:#a35b00">没有素材</span></div>')
    return ''.join(blocks)


def _card(candidate: ListingCandidate, index: int) -> str:
    tone = 'needs' if candidate.questions else 'ready'
    parts = [f'<article class="card {tone}">',
             '<div class="head">',
             f'<div class="idx">{index}</div>',
             f'<h3>{_esc(candidate.display_name)}</h3>',
             _badge(candidate), '</div>',
             _facts(candidate), _assets(candidate)]
    if candidate.notes:
        notes = '；'.join(f'<code>{_esc(note)}</code>' for note in candidate.notes)
        parts.append(f'<div class="notes">目录备注（生图时要遵守）：{notes}</div>')
    if candidate.questions:
        items = ''.join(f'<li>{_esc(question)}</li>' for question in candidate.questions)
        parts.append(f'<div class="asks"><h4>需要你确认</h4><ul class="tight">{items}</ul></div>')
    parts.append('</article>')
    return ''.join(parts)


def _coverage_table(plan: IntakePlan) -> str:
    covered: dict[str, list[str]] = {}
    for candidate in plan.candidates:
        if candidate.match.row is not None:
            covered.setdefault(candidate.match.row.name, []).append(candidate.display_name)
    rows = []
    for row in plan.categories:
        names = covered.get(row.name, [])
        mark = (f'<span class="yes">有（{_esc("、".join(names))}）</span>' if names
                else '<span class="no">缺素材</span>')
        rows.append(
            f'<tr><td>{_esc(row.major)}</td><td>{_esc(row.name)}</td>'
            f'<td class="num">{row.minimum_order if row.minimum_order is not None else "?"}</td>'
            f'<td>{mark}</td></tr>')
    return ('<table><thead><tr><th>大类</th><th>品类</th><th>起订量</th><th>素材</th></tr></thead>'
            '<tbody>' + ''.join(rows) + '</tbody></table>')


def render_html(plan: IntakePlan) -> str:
    ready = [item for item in plan.candidates if not item.questions]
    pending = [item for item in plan.candidates if item.questions]
    folder_name = Path(plan.root).name

    parts = [
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f'<title>上架方案 · {_esc(folder_name)}</title>',
        f'<style>{CSS}</style></head><body><div class="wrap">',
        f'<h1>{_esc(folder_name)}</h1>',
        f'<div class="sub">参数表：{_esc(plan.workbook_name or "未找到")}　·　'
        f'这个页面只呈现解读结果，没有生成图、没有写平台、没有改动任何文件</div>',
        '<div class="stats">',
        f'<div class="stat"><b>{plan.scanned_files}</b><span>张图片</span></div>',
        f'<div class="stat"><b>{len(plan.candidates)}</b><span>个商品候选</span></div>',
        f'<div class="stat ok"><b>{len(ready)}</b><span>可直接开工</span></div>',
        f'<div class="stat warn"><b>{len(pending)}</b><span>需要你拍板</span></div>',
        f'<div class="stat"><b>{len(plan.categories)}</b><span>参数表品类</span></div>',
        '</div>',
    ]

    parts.append('<h2>商品候选</h2>')
    for index, candidate in enumerate(plan.candidates, 1):
        parts.append(_card(candidate, index))

    if plan.loose_groups:
        parts.append('<h2>挂不上归属的素材</h2>')
        rows = ''.join(
            f'<li><code>{_esc(group.folder)}</code>'
            f'<span class="dim">{group.count} 张 · {group.sizes}</span></li>'
            for group in plan.loose_groups)
        parts.append(f'<div class="card needs"><div class="assets"><ul class="tight">{rows}</ul>'
                     '</div></div>')

    if plan.categories:
        parts.append('<h2>参数表覆盖情况</h2>')
        parts.append(_coverage_table(plan))

    if plan.questions:
        items = ''.join(f'<li>{_esc(question)}</li>' for question in plan.questions)
        parts.append('<h2>整体待确认</h2>')
        parts.append(f'<div class="card needs"><ul class="tight">{items}</ul></div>')

    if plan.skipped_files:
        rows = ''.join(f'<li><code>{_esc(name)}</code></li>' for name in plan.skipped_files)
        parts.append('<h2>读不了的图片</h2>')
        parts.append(f'<details open><summary>{len(plan.skipped_files)} 个</summary>'
                     f'<ul class="tight">{rows}</ul></details>')

    parts.append('<footer>由 folder_intake 生成 · 只读解读，未经确认不会执行任何动作</footer>')
    parts.append('</div></body></html>')
    return ''.join(parts)

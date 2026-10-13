"""把「文件夹解析结果 → 执行器输入」这条桥的结果渲染成一张给人看的确认单。

用法：
    python scripts/intake_to_sheet.py <文件夹> [--candidate <编号>]
                                      [--set N] [--platform-category "…"]
                                      [--html artifacts/draft-request-review.html]

不带 --candidate 时会把所有候选都列出来（含各自的待办），方便先挑一个再细化。

这张单子要说清三件事，缺一不可：
  1. **打算写什么**（标题、主图哪一套、详情图、属性、价格库存件重尺）
  2. **每个值是从哪来的**（文件夹 / 参数表 / 类目模板 / 你给的）
  3. **还缺什么、有什么要拍板**（blocked 与 asks、候选自带的疑问）

不碰浏览器、不写任何平台内容。
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'backend'))

from app.services.folder_intake import build_plan          # noqa: E402
from app.services.listing_browser.from_intake import build_draft_request  # noqa: E402

DEFAULT_FOLDER = (r"C:\Users\30290\Desktop\电商部署"
                  r"\20260723包装类图片及基本订制参数")


def esc(text) -> str:
    return html.escape(str(text if text is not None else ''))


def render_sheet(result: dict, title: str) -> str:
    sheet = result['sheet']
    candidate = sheet['candidate']

    def rows(items: list[str], empty: str = '（没有）') -> str:
        if not items:
            return f'<p class="muted">{esc(empty)}</p>'
        return '<ul>' + ''.join(f'<li>{esc(item)}</li>' for item in items) + '</ul>'

    def paths(items: list[str]) -> str:
        if not items:
            return '<p class="muted">（没有）</p>'
        lines = ''.join(
            f'<li><code>{esc(Path(path).name)}</code>'
            f'<span class="muted">{esc(str(Path(path).parent))}</span></li>'
            for path in items)
        return f'<ul class="files">{lines}</ul>'

    will = sheet['will_write']
    dims = will.get('dimensions') or {}
    dim_text = ' / '.join(f'{key}={value}' for key, value in dims.items()) or '（未提供）'

    attributes = sheet['attributes'] or {}
    attribute_text = ('<ul>' + ''.join(
        f'<li><b>{esc(name)}</b> = {esc(value)}</li>'
        for name, value in attributes.items()) + '</ul>') if attributes \
        else '<p class="muted">（没有可自动填的值）</p>'

    state = 'ready' if result['ready'] else 'not-ready'
    banner = ('可以直接执行' if result['ready']
              else f"还不能执行：{len(result['blocked'])} 项卡住、{len(result['asks'])} 项待你给值")

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>上架确认单 · {esc(candidate['display_name'])}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ font: 15px/1.7 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         color: #1f2328; background: #f6f7f9; margin: 0; padding: 32px 20px 64px; }}
  main {{ max-width: 980px; margin: 0 auto; }}
  h1 {{ font-size: 24px; margin: 0 0 6px; }}
  h2 {{ font-size: 16px; margin: 28px 0 10px; padding-bottom: 6px;
        border-bottom: 1px solid #e3e6ea; }}
  .sub {{ color: #5c6570; margin: 0 0 20px; }}
  .banner {{ border-radius: 10px; padding: 12px 16px; font-weight: 600;
             margin-bottom: 20px; }}
  .banner.ready {{ background: #e8f6ee; color: #1a6b3d; border: 1px solid #b7e0c8; }}
  .banner.not-ready {{ background: #fff6e5; color: #8a5a00; border: 1px solid #f0d59a; }}
  .card {{ background: #fff; border: 1px solid #e3e6ea; border-radius: 12px;
           padding: 16px 20px; margin-bottom: 14px; }}
  .grid {{ display: grid; grid-template-columns: 200px 1fr; gap: 6px 16px; }}
  .grid dt {{ color: #5c6570; }}
  .grid dd {{ margin: 0; }}
  ul {{ margin: 4px 0 0; padding-left: 20px; }}
  ul.files li {{ margin-bottom: 2px; }}
  ul.files .muted {{ margin-left: 8px; font-size: 12px; }}
  code {{ background: #f2f4f6; padding: 1px 5px; border-radius: 4px; font-size: 13px; }}
  .muted {{ color: #7a838d; }}
  .two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
  @media (max-width: 720px) {{ .two, .grid {{ grid-template-columns: 1fr; }} }}
</style></head><body><main>

<h1>{esc(title)}</h1>
<p class="sub">候选：<b>{esc(candidate['display_name'])}</b>
  · 参数表品类：{esc(candidate['category'])}
  · 起订量：{esc(candidate['minimum_order'])}
  · 匹配置信度：{esc(candidate['category_confidence'])}</p>

<div class="banner {state}">{esc(banner)}</div>

<h2>打算写什么</h2>
<div class="card">
  <dl class="grid">
    <dt>商品标题</dt><dd>{esc(will.get('title') or '（待给）')}</dd>
    <dt>单价</dt><dd>{esc(will.get('price') or '（待给）')}</dd>
    <dt>可售数量</dt><dd>{esc(will.get('stock') if will.get('stock') is not None else '（待给）')}</dd>
    <dt>件重尺</dt><dd>{esc(dim_text)}</dd>
    <dt>类目属性</dt><dd>{attribute_text}</dd>
    <dt>保存草稿</dt><dd>{'会存' if will.get('save_draft') else '不存'}</dd>
    <dt>发布</dt><dd>{'<b>会点发布</b>' if will.get('publish') else '不发布（只写草稿）'}</dd>
  </dl>
</div>

<h2>主图（{len(sheet['main_images'])} 张）</h2>
<div class="card">{paths(sheet['main_images'])}</div>

<h2>详情图（{len(sheet['detail_images'])} 张）</h2>
<div class="card">{paths(sheet['detail_images'])}</div>

<h2>卡住的地方（不补齐就跑不动）</h2>
<div class="card">{rows(result['blocked'], '没有卡住的地方')}</div>

<h2>需要你给的值</h2>
<div class="card">{rows(result['asks'], '没有待办')}</div>

{('<h2>可选但没自动用上的素材</h2><div class="card">' + rows(sheet['offers'])
  + '</div>') if sheet['offers'] else ''}

<h2>要你拍板的问题</h2>
<div class="card">{rows(sheet['questions'], '没有悬而未决的问题')}</div>

<h2>事实说明（每个值的来历）</h2>
<div class="card">{rows(sheet['notes'], '没有额外说明')}</div>

</main></body></html>
"""


def render_overview(plan, requests: list[dict]) -> str:
    rows_html = []
    for result in requests:
        sheet = result['sheet']
        candidate = sheet['candidate']
        rows_html.append(
            '<tr>'
            f"<td><b>{esc(candidate['display_name'])}</b><br>"
            f"<span class='muted'>{esc(candidate['category'])}</span></td>"
            f"<td>{len(sheet['main_images'])}</td>"
            f"<td>{len(sheet['detail_images'])}</td>"
            f"<td>{len(result['blocked'])}</td>"
            f"<td>{len(result['asks'])}</td>"
            f"<td>{'可以执行' if result['ready'] else '待补'}</td>"
            '</tr>')
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>文件夹 → 上架候选总览</title>
<style>
  body {{ font: 15px/1.7 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         color: #1f2328; background: #f6f7f9; margin: 0; padding: 32px 20px 64px; }}
  main {{ max-width: 980px; margin: 0 auto; }}
  h1 {{ font-size: 24px; margin: 0 0 6px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff;
           border: 1px solid #e3e6ea; border-radius: 12px; overflow: hidden; }}
  th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #eef1f4; }}
  th {{ background: #f9fafb; color: #5c6570; font-weight: 600; }}
  tr:last-child td {{ border-bottom: 0; }}
  .muted {{ color: #7a838d; font-size: 13px; }}
</style></head><body><main>
<h1>这个文件夹能上哪些商品</h1>
<p>共 {len(requests)} 个候选。每个都要先补齐"卡住的项"和"待你给的值"才能执行。</p>
<table><thead><tr>
  <th>候选</th><th>主图</th><th>详情图</th><th>卡住</th><th>待给值</th><th>状态</th>
</tr></thead><tbody>{''.join(rows_html)}</tbody></table>
</main></body></html>
"""


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='把文件夹解析结果渲染成上架确认单')
    parser.add_argument('folder', nargs='?', default=DEFAULT_FOLDER)
    parser.add_argument('--candidate', help='候选编号（不给就出一张总览）')
    parser.add_argument('--set', type=int, dest='main_set_index',
                        help='用第几套主图（从 1 数）')
    parser.add_argument('--platform-category', help='平台类目路径，如 包装 > 纸类包装容器 > 纸盒')
    parser.add_argument('--create-draft', action='store_true',
                        help='按「新建草稿」出单（新商品走这条；要配 --product-type）')
    parser.add_argument('--product-type', choices=('现货', '加工定制'),
                        help='商品类型，决定平台渲染哪一套发布表单')
    parser.add_argument('--html', default=str(PROJECT_ROOT / 'artifacts'
                                              / 'draft-request-review.html'))
    parser.add_argument('--json', dest='json_path',
                        default=str(PROJECT_ROOT / 'artifacts'
                                    / 'draft-request-review.json'))
    args = parser.parse_args()

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f'不是目录：{folder}', file=sys.stderr)
        return 2

    plan = build_plan(folder)
    print(f'解析：{plan.scanned_files} 张图，{len(plan.candidates)} 个候选')

    if not args.candidate:
        requests = [build_draft_request(plan, candidate.key, request_id=f'preview-{index}')
                    for index, candidate in enumerate(plan.candidates)]
        Path(args.html).write_text(render_overview(plan, requests), encoding='utf-8')
        Path(args.json_path).write_text(
            json.dumps(requests, ensure_ascii=False, indent=2), encoding='utf-8')
        print()
        for index, result in enumerate(requests):
            sheet = result['sheet']
            print(f"  {index + 1}. {sheet['candidate']['display_name']:<14}"
                  f" 主图 {len(sheet['main_images']):>2}  详情 {len(sheet['detail_images']):>2}"
                  f"  卡住 {len(result['blocked'])}  待给 {len(result['asks'])}"
                  f"  {'可以执行' if result['ready'] else '待补'}")
        print()
        print(f'总览已写入 {args.html}')
        print('挑一个候选加 --candidate 就能出细单')
        return 0

    result = build_draft_request(
        plan, args.candidate, request_id='preview',
        main_set_index=(args.main_set_index - 1) if args.main_set_index else None,
        platform_category=args.platform_category,
        create_draft=args.create_draft,
        product_type=args.product_type)
    title = f"上架确认单 · {result['sheet']['candidate']['display_name']}"
    Path(args.html).write_text(render_sheet(result, title), encoding='utf-8')
    Path(args.json_path).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')

    print()
    print(f"候选：{result['sheet']['candidate']['display_name']}")
    print(f"  主图 {len(result['sheet']['main_images'])} 张，"
          f"详情图 {len(result['sheet']['detail_images'])} 张")
    print(f"  卡住 {len(result['blocked'])} 项、待给值 {len(result['asks'])} 项"
          f"、要拍板 {len(result['sheet']['questions'])} 个")
    print(f"  状态：{'可以执行' if result['ready'] else '待补'}")
    print()
    print(f'细单已写入 {args.html}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

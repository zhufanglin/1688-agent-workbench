"""python -m app.services.listing_offline PRODUCT_JSON --output DIRECTORY"""
import argparse
import json
from pathlib import Path

from .core import TaskStore, build_plan, render_preview, validate_product


def main():
    parser = argparse.ArgumentParser(description='仅生成本地商品资料检查和预览，不连接店铺')
    parser.add_argument('product', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    product = json.loads(args.product.read_text(encoding='utf-8-sig'))
    errors = validate_product(product, args.product.parent)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    store = TaskStore(output / 'tasks.sqlite3')
    task_id = store.create(product)
    current = store.get(task_id)['status']
    folder = output / task_id
    folder.mkdir(exist_ok=True)
    report = {'task_id': task_id, 'mode': 'offline_only', 'issues': errors,
              'store_connected': False, 'browser_executed': False, 'published': False}
    if errors:
        if current in ('NEW', 'PREPARED'):
            store.transition(task_id, 'BLOCKED', '\n'.join(errors))
        report['status'] = 'BLOCKED'
    elif current in ('CANCELLED', 'PAUSED', 'BLOCKED'):
        report['status'] = current
        report['issues'] = ['任务已停止；PAUSED 可显式恢复，BLOCKED 应修正资料后创建新任务']
    else:
        if current == 'NEW':
            store.transition(task_id, 'PREPARED', '本地资料检查通过，尚未核实平台类目要求')
        plan = build_plan(product)
        (folder / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
        (folder / 'preview.html').write_text(render_preview(product, plan), encoding='utf-8')
        if current != 'OFFLINE_READY':
            store.transition(task_id, 'OFFLINE_READY', '已导出离线预览；未执行网页填写')
        report.update(status='OFFLINE_READY', preview=str(folder / 'preview.html'))
    (folder / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['status'] == 'OFFLINE_READY' else 2


if __name__ == '__main__':
    raise SystemExit(main())

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

# 平台的图片要求，直接抄草稿页自己写的那句提示：
#   "比例1:1，尺寸800px及以上，小于5MB，格式为PNG/JPEG/JPG/BMP"
# 这些不是我们的偏好，是平台会在**保存时**用它自己的前端校验拦下来的硬约束。
# 校验放在资料侧，是为了把"填到一半被拦住"提前成"建任务时就报清楚"——
# 实测：非 1:1 或小于 800px 的主图，平台会拦下保存，而执行器此时已经写了大半字段。
PLATFORM_IMAGE_FORMATS = ('PNG', 'JPEG', 'BMP')
PLATFORM_MAIN_MIN_SIDE = 800
PLATFORM_MAIN_RATIO_TOLERANCE = 0.02
PLATFORM_IMAGE_MAX_BYTES = 5 * 1024 * 1024


def platform_image_issues(prefix, image_format, size, byte_size, role):
    """按平台要求检查一张图，返回可读的问题列表（空列表 = 通过）。

    只对 `main` 强制 1:1 与最小边长：那句提示讲的是主图。其余素材仍按格式与体积把关。
    报错要具体到"哪一张、违反了哪一条、当前是什么"，否则用户只知道"卡住了"。
    """
    issues = []
    if image_format not in PLATFORM_IMAGE_FORMATS:
        issues.append(
            f'{prefix}: 平台只接受 PNG/JPEG/BMP，当前 {image_format or "未知"}'
            f'（WebP/GIF 等保存时会被拦下，请先转成 PNG 或 JPEG）')
    width, height = (size or (0, 0))
    if byte_size > PLATFORM_IMAGE_MAX_BYTES:
        issues.append(
            f'{prefix}: 文件 {byte_size / 1048576:.1f}MB 超过平台 5MB 上限')
    if role == 'main':
        if min(width, height) < PLATFORM_MAIN_MIN_SIDE:
            issues.append(
                f'{prefix}: 主图边长需 ≥{PLATFORM_MAIN_MIN_SIDE}px，当前 {width}×{height}')
        if not height or abs(width / height - 1) > PLATFORM_MAIN_RATIO_TOLERANCE:
            issues.append(
                f'{prefix}: 主图必须 1:1，当前 {width}×{height}（{width / max(height, 1):.2f}:1）')
    return issues


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def validate_product(product, root):
    """Collect material errors without inventing facts or accessing remote URLs."""
    errors = []
    if not isinstance(product, dict):
        return ['商品资料必须是 JSON 对象']
    root = Path(root).resolve()

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    for key in ('product_id', 'store_name', 'category', 'title', 'description'):
        if not text(product.get(key)):
            errors.append(f'{key}: 缺少非空文字')
    if product.get('schema_version') != 'listing.local.v1':
        errors.append('schema_version: 必须为 listing.local.v1')
    if product.get('platform') != '1688':
        errors.append('platform: 本地资料格式目前为 1688')
    if type(product.get('test_data')) is not bool:
        errors.append('test_data: 必须明确是测试数据还是真实资料')
    minimum = product.get('minimum_order')
    if type(minimum) is not int or minimum < 1:
        errors.append('minimum_order: 必须为正整数')
    attrs = product.get('attributes')
    if not isinstance(attrs, dict) or not attrs or not all(text(k) and text(v) for k, v in attrs.items()):
        errors.append('attributes: 需要非空属性名和属性值')
    logistics = product.get('logistics')
    for key in ('shipping_template', 'dispatch_from', 'lead_time'):
        if not isinstance(logistics, dict) or not text(logistics.get(key)):
            errors.append(f'logistics.{key}: 缺少真实设置或明确的测试值')

    media = product.get('media')
    media_ids = set()
    roles = set()
    if not isinstance(media, list) or not media:
        errors.append('media: 至少提供一张主图')
        media = []
    for index, asset in enumerate(media):
        prefix = f'media[{index}]'
        if not isinstance(asset, dict):
            errors.append(f'{prefix}: 必须为对象')
            continue
        identity = asset.get('id')
        if not text(identity) or identity in media_ids:
            errors.append(f'{prefix}.id: 缺失或重复')
        else:
            media_ids.add(identity)
        role = asset.get('role')
        if role not in ('main', 'detail', 'sku'):
            errors.append(f'{prefix}.role: 仅接受 main/detail/sku')
        else:
            roles.add(role)
        relative = asset.get('path')
        if not text(relative):
            errors.append(f'{prefix}.path: 缺少相对路径')
            continue
        path = Path(relative)
        if path.is_absolute() or '..' in path.parts or ':' in relative:
            errors.append(f'{prefix}.path: 必须位于资料目录内')
            continue
        resolved = (root / path).resolve()
        if not resolved.is_relative_to(root):
            errors.append(f'{prefix}.path: 不可逃逸资料目录')
            continue
        try:
            if hashlib.sha256(resolved.read_bytes()).hexdigest() != asset.get('sha256'):
                errors.append(f'{prefix}: SHA256 不一致，需重新审核图片')
            with Image.open(resolved) as image:
                image.verify()
            with Image.open(resolved) as image:
                image.load()
                errors.extend(platform_image_issues(
                    prefix, image.format, image.size, resolved.stat().st_size, role))
        except (OSError, ValueError, Image.DecompressionBombError):
            errors.append(f'{prefix}: 图片不存在、损坏或无法安全读取')
    if 'main' not in roles:
        errors.append('media: 缺少 main 主图')

    skus = product.get('skus')
    if not isinstance(skus, list) or not skus:
        errors.append('skus: 至少提供一个规格')
        skus = []
    ids, combinations = set(), set()
    dimensions = None
    for index, sku in enumerate(skus):
        prefix = f'skus[{index}]'
        if not isinstance(sku, dict):
            errors.append(f'{prefix}: 必须为对象')
            continue
        identity = sku.get('id')
        if not text(identity) or identity in ids:
            errors.append(f'{prefix}.id: 缺失或重复')
        else:
            ids.add(identity)
        specs = sku.get('specs')
        if not isinstance(specs, dict) or not specs or not all(text(k) and text(v) for k, v in specs.items()):
            errors.append(f'{prefix}.specs: 需要非空规格名和值')
        else:
            combination = canonical({k.strip(): v.strip() for k, v in specs.items()})
            if combination in combinations:
                errors.append(f'{prefix}: 重复规格组合')
            combinations.add(combination)
            if dimensions is not None and set(specs) != dimensions:
                errors.append(f'{prefix}.specs: 各 SKU 规格维度不一致')
            dimensions = set(specs)
        price = sku.get('price')
        if not isinstance(price, str) or not re.fullmatch(r'(0|[1-9][0-9]{0,9})\.[0-9]{2}', price) or not any(c in '123456789' for c in price):
            errors.append(f'{prefix}.price: 使用大于零、两位小数的字符串，如 19.90')
        if type(sku.get('stock')) is not int or sku['stock'] < 0:
            errors.append(f'{prefix}.stock: 必须为非负整数')
        image_id = sku.get('image_id')
        if not text(image_id) or image_id not in media_ids:
            errors.append(f'{prefix}.image_id: 未对应资料包图片')

    errors.extend(validate_platform_binding(product.get('platform_binding')))
    return errors


# 平台绑定是"资料里可以带上、但永远不构成发布授权"的一段元数据。
# 执行器靠它定位草稿；把发布相关的键写进来会被直接拒，避免资料侧偷偷放大权限。
FORBIDDEN_BINDING_KEYS = (
    'publish', 'publish_ready', 'publish_at', 'auto_publish', 'autoPublish',
)
BINDING_TEXT_KEYS = ('draft_id', 'store_id', 'category_id', 'shipping_template_id')


def validate_platform_binding(binding):
    """Validate the optional `platform_binding` block. Absent is fine."""
    if binding is None:
        return []
    if not isinstance(binding, dict):
        return ['platform_binding: 若提供必须为对象']
    errors = []
    for key in FORBIDDEN_BINDING_KEYS:
        if key in binding:
            errors.append(f'platform_binding.{key}: 资料不得携带发布授权，发布只能由人工在平台完成')
    for key in BINDING_TEXT_KEYS:
        value = binding.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(f'platform_binding.{key}: 必须为非空文字或 null')
    field_map = binding.get('field_map')
    if field_map is not None:
        if not isinstance(field_map, dict):
            errors.append('platform_binding.field_map: 必须为对象')
        elif not all(isinstance(k, str) and k.strip() for k in field_map):
            errors.append('platform_binding.field_map: 键必须为非空文字')
    return errors


def build_plan(product):
    sections = (
        ('identity', ('store_name', 'category', 'product_id')),
        ('content', ('title', 'description', 'attributes')),
        ('media', ('media',)),
        ('skus', ('skus', 'minimum_order')),
        ('logistics', ('logistics',)),
    )
    return [dict(id=f'local-{index}', section=name, operation='review_local',
                 values={key: product[key] for key in keys})
            for index, (name, keys) in enumerate(sections, 1)]


def render_preview(product, plan):
    title = html.escape(product['title'])
    sections = ''.join('<section><h2>' + html.escape(item['section']) + '</h2><pre>' +
                       html.escape(json.dumps(item['values'], ensure_ascii=False, indent=2)) +
                       '</pre></section>' for item in plan)
    label = '测试数据，不得作为真实商品事实' if product['test_data'] else '用户提供资料，仍需店铺页面核验'
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>商品离线预览</title><style>body{max-width:900px;margin:32px auto;padding:20px;'
            'font-family:system-ui;background:#f4f7fb;color:#17253b}section{background:white;'
            'padding:20px;margin:16px 0;border-radius:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere}'
            '</style><h1>' + title + '</h1><p>离线资料预览 · 未连接店铺 · 未填写真实页面 · 未保存或发布</p><p>' +
            label + '</p>' + sections + '</html>')


class TaskStore:
    transitions = {
        'NEW': {'PREPARED', 'BLOCKED', 'CANCELLED'},
        'PREPARED': {'OFFLINE_READY', 'PAUSED', 'BLOCKED', 'CANCELLED'},
        'PAUSED': {'PREPARED', 'CANCELLED'},
        'BLOCKED': set(), 'CANCELLED': set(), 'OFFLINE_READY': set(),
    }

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS local_listing_tasks (
                id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS local_listing_events (
                seq INTEGER PRIMARY KEY, task_id TEXT NOT NULL, status TEXT NOT NULL,
                note TEXT NOT NULL, at TEXT NOT NULL);''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, product):
        snapshot = canonical(product)
        identity = hashlib.sha256(snapshot.encode()).hexdigest()
        with self.connect() as db:
            created = db.execute('INSERT OR IGNORE INTO local_listing_tasks VALUES (?, ?, ?)',
                                 (identity, snapshot, 'NEW')).rowcount
            if created:
                db.execute('INSERT INTO local_listing_events(task_id,status,note,at) VALUES(?,?,?,?)',
                           (identity, 'NEW', '已保存离线商品快照', datetime.now(timezone.utc).isoformat()))
        return identity

    def get(self, identity):
        with self.connect() as db:
            row = db.execute('SELECT * FROM local_listing_tasks WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError(identity)
            result = dict(row)
            result['events'] = [dict(event) for event in db.execute(
                'SELECT status,note,at FROM local_listing_events WHERE task_id=? ORDER BY seq', (identity,))]
            return result

    def transition(self, identity, status, note):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM local_listing_tasks WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError(identity)
            if status not in self.transitions[row['status']]:
                raise ValueError(f'不可从 {row["status"]} 转为 {status}')
            db.execute('UPDATE local_listing_tasks SET status=? WHERE id=?', (status, identity))
            db.execute('INSERT INTO local_listing_events(task_id,status,note,at) VALUES(?,?,?,?)',
                       (identity, status, note, datetime.now(timezone.utc).isoformat()))

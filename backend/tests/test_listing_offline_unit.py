import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from app.services.listing_offline.core import (
    TaskStore, build_plan, platform_image_issues, render_preview, validate_product,
)


class OfflineListingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        Image.new('RGB', (800, 800), 'white').save(self.root / 'cup.png')
        self.product = {
            'schema_version': 'listing.local.v1', 'platform': '1688',
            'test_data': True, 'product_id': 'cup-test', 'store_name': '测试店铺',
            'category': '测试类目/保温杯', 'title': '测试杯',
            'description': '仅用于离线测试', 'attributes': {'容量': '500mL'},
            'minimum_order': 2,
            'logistics': {'shipping_template': '测试运费模板', 'dispatch_from': '测试仓', 'lead_time': '测试时效'},
            'media': [{'id': 'main', 'path': 'cup.png', 'role': 'main',
                       'sha256': hashlib.sha256((self.root / 'cup.png').read_bytes()).hexdigest()}],
            'skus': [{'id': 'black', 'specs': {'颜色': '黑色'}, 'price': '19.90', 'stock': 100, 'image_id': 'main'}],
        }

    def test_complete_fixture_and_plan(self):
        self.assertEqual(validate_product(self.product, self.root), [])
        plan = build_plan(self.product)
        self.assertEqual(plan[-1]['section'], 'logistics')
        self.assertTrue(all(item['operation'] == 'review_local' for item in plan))
        self.assertIn('19.90', str(plan))

    def test_platform_binding_is_optional_and_carries_no_publish_authority(self):
        # 不提供 一律合法（这是可选字段）
        self.assertEqual(validate_product(self.product, self.root), [])

        bound = copy.deepcopy(self.product)
        bound['platform_binding'] = {
            'draft_id': '6aa66093e4b0b49e2e8873c4',
            'category_id': '122962005',
            'store_id': None,
            'shipping_template_id': None,
            'field_map': {'color_spec': '青绿色', 'weight_g': 300},
        }
        self.assertEqual(validate_product(bound, self.root), [])

    def test_platform_binding_rejects_publish_authority_and_malformed_values(self):
        for key in ('publish', 'publish_ready', 'auto_publish'):
            product = copy.deepcopy(self.product)
            product['platform_binding'] = {'draft_id': 'x', key: True}
            issues = validate_product(product, self.root)
            self.assertTrue(any(key in e for e in issues), (key, issues))
            self.assertTrue(any('发布只能由人工' in e for e in issues), issues)

        product = copy.deepcopy(self.product)
        product['platform_binding'] = 'not-an-object'
        self.assertTrue(any('必须为对象' in e for e in validate_product(product, self.root)))

        product = copy.deepcopy(self.product)
        product['platform_binding'] = {'draft_id': '   '}
        self.assertTrue(any('draft_id' in e for e in validate_product(product, self.root)))

        product = copy.deepcopy(self.product)
        product['platform_binding'] = {'draft_id': 'x', 'field_map': ['not', 'a', 'map']}
        self.assertTrue(any('field_map' in e for e in validate_product(product, self.root)))

    def test_missing_materials_and_fields_reported_together(self):
        self.product['store_name'] = ''
        self.product['media'][0]['path'] = 'missing.png'
        issues = validate_product(self.product, self.root)
        self.assertTrue(any('store_name' in e for e in issues))
        self.assertTrue(any('media[0]' in e for e in issues))

    def test_rejects_duplicate_specs_and_unknown_image(self):
        duplicate = copy.deepcopy(self.product['skus'][0])
        duplicate.update(id='another', image_id='unknown')
        self.product['skus'].append(duplicate)
        issues = validate_product(self.product, self.root)
        self.assertTrue(any('重复规格' in e for e in issues))
        self.assertTrue(any('image_id' in e for e in issues))

    def test_media_escape_and_tampering(self):
        self.product['media'][0]['path'] = '../outside.png'
        self.assertTrue(any('目录' in e for e in validate_product(self.product, self.root)))
        self.product['media'][0]['path'] = 'cup.png'
        self.product['media'][0]['sha256'] = '0' * 64
        self.assertTrue(any('SHA256' in e for e in validate_product(self.product, self.root)))

    def test_invalid_price_and_stock(self):
        for price in ('NaN', '0', '1.001', 19.9):
            self.product['skus'][0]['price'] = price
            self.assertTrue(any('price' in e for e in validate_product(self.product, self.root)))
        self.product['skus'][0].update(price='19.90', stock=True)
        self.assertTrue(any('stock' in e for e in validate_product(self.product, self.root)))

    def test_store_persistence_idempotence_and_transitions(self):
        store = TaskStore(self.root / 'tasks.db')
        first = store.create(self.product)
        self.assertEqual(first, store.create(self.product))
        store.transition(first, 'PREPARED', '资料完整')
        store.transition(first, 'PAUSED', '人工暂停')
        reopened = TaskStore(self.root / 'tasks.db')
        self.assertEqual(reopened.get(first)['status'], 'PAUSED')
        reopened.transition(first, 'PREPARED', '恢复')
        reopened.transition(first, 'OFFLINE_READY', '离线预览已生成')
        with self.assertRaises(ValueError):
            reopened.transition(first, 'PUBLISHED', '不能发布')
        changed = copy.deepcopy(self.product)
        changed['skus'][0]['price'] = '20.00'
        self.assertNotEqual(first, reopened.create(changed))

    def test_cancel_is_terminal(self):
        store = TaskStore(self.root / 'tasks.db')
        task_id = store.create(self.product)
        store.transition(task_id, 'CANCELLED', '取消')
        with self.assertRaises(ValueError):
            store.transition(task_id, 'PREPARED', '恢复')

    def test_preview_is_escaped_and_labels_offline(self):
        self.product['title'] = '<script>alert(1)</script>'
        html = render_preview(self.product, build_plan(self.product))
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('离线', html)
        self.assertIn('未连接店铺', html)

    def test_cli_end_to_end_and_rechecks_changed_media(self):
        source = self.root / 'product.json'
        source.write_text(json.dumps(self.product), encoding='utf-8')
        command = [sys.executable, '-m', 'app.services.listing_offline', str(source),
                   '--output', str(self.root / 'output')]
        environment = dict(os.environ, PYTHONIOENCODING='utf-8')
        first = subprocess.run(command, capture_output=True, encoding='utf-8', env=environment)
        self.assertEqual(first.returncode, 0, first.stderr)
        report = json.loads(first.stdout)
        self.assertEqual(report['status'], 'OFFLINE_READY')
        self.assertFalse(report['browser_executed'])
        self.assertTrue(Path(report['preview']).is_file())
        again = subprocess.run(command, capture_output=True, encoding='utf-8', env=environment)
        self.assertEqual(json.loads(again.stdout)['task_id'], report['task_id'])
        Image.new('RGB', (800, 800), 'black').save(self.root / 'cup.png')
        changed = subprocess.run(command, capture_output=True, encoding='utf-8', env=environment)
        self.assertEqual(changed.returncode, 2, changed.stderr)
        self.assertEqual(json.loads(changed.stdout)['status'], 'BLOCKED')


if __name__ == '__main__':
    unittest.main()


class PlatformImageRuleTests(unittest.TestCase):
    """平台对图片的硬要求，直接抄草稿页自己的提示：
    "比例1:1，尺寸800px及以上，小于5MB，格式为PNG/JPEG/JPG/BMP"。

    这些规则以前没人检查，夹具里塞的是 16×16 的小图，测试全绿——
    但真实用户上传一张手机竖拍照片就会在"保存草稿"那一步被平台拦下。
    """

    def test_main_image_must_be_one_to_one(self):
        issues = platform_image_issues('media[0]', 'JPEG', (3024, 4032), 2 * 1024 * 1024, 'main')
        self.assertEqual(len(issues), 1)
        self.assertIn('1:1', issues[0])
        self.assertIn('3024×4032', issues[0])

    def test_main_image_must_be_at_least_800px(self):
        issues = platform_image_issues('media[0]', 'PNG', (640, 640), 100 * 1024, 'main')
        self.assertEqual(len(issues), 1)
        self.assertIn('≥800px', issues[0])

    def test_only_png_jpeg_bmp_are_accepted(self):
        for image_format in ('WEBP', 'GIF', None):
            issues = platform_image_issues('media[0]', image_format, (1000, 1000), 1024, 'main')
            self.assertTrue(any('PNG/JPEG/BMP' in issue for issue in issues), image_format)

    def test_size_limit_is_five_megabytes(self):
        issues = platform_image_issues('media[0]', 'JPEG', (1000, 1000), 6 * 1024 * 1024, 'main')
        self.assertTrue(any('5MB' in issue for issue in issues))

    def test_non_main_images_only_need_format_and_size(self):
        # 附图不强制 1:1：横幅图是合法素材
        self.assertEqual(
            platform_image_issues('media[1]', 'PNG', (1200, 400), 1 * 1024 * 1024, 'sku'), [])

    def test_a_compliant_main_image_passes(self):
        self.assertEqual(
            platform_image_issues('media[0]', 'JPEG', (1080, 1080), 246 * 1024, 'main'), [])


class ProductImageValidationTests(unittest.TestCase):
    """资料校验要连着平台的图片规则一起看，否则"资料 OK"并不等于"写得进平台"。"""

    def test_non_square_main_image_makes_the_material_invalid(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            Image.new('RGB', (1000, 500), 'white').save(root / 'wide.png')
            product = {
                'schema_version': 'listing.local.v1', 'platform': '1688', 'test_data': True,
                'product_id': 'cup', 'store_name': '店铺', 'category': '类目/子类',
                'title': '标题', 'description': '描述', 'attributes': {'容量': '500mL'},
                'minimum_order': 1,
                'logistics': {'shipping_template': '模板', 'dispatch_from': '仓', 'lead_time': '48小时'},
                'media': [{
                    'id': 'main', 'path': 'wide.png', 'role': 'main',
                    'sha256': hashlib.sha256((root / 'wide.png').read_bytes()).hexdigest(),
                }],
                'skus': [{'id': 'one', 'specs': {'款式': '单款'}, 'price': '19.90', 'stock': 5,
                          'image_id': 'main'}],
            }
            issues = validate_product(product, root)
            self.assertTrue(any('1:1' in issue for issue in issues), issues)

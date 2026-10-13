"""folder_intake 的单元测试。

重点不是覆盖率，是守住三条判断规则：

1. 文件名里的具体品名可以推翻目录归类 —— 茶叶盒落在「食品类包装彩盒」里，
   实际该按茶叶礼盒的起订量 500 算，不是 1000。
2. 只有真的换了品类才提示口径冲突。同义的名字（3c数码盒 落在 3C数码彩盒主图 里）
   不算冲突，否则提示会淹没真正要看的。
3. 详情页就近挂靠，挂不上就交给用户，不硬塞给某一个品类。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from PIL import Image

from app.services.folder_intake import build_plan
from app.services.folder_intake.models import CategoryRow
from app.services.folder_intake.semantics import (
    detect_role,
    extract_notes,
    is_set_folder,
    match_category,
    resolve_across_labels,
    strip_noise,
)

HEADER = ('大类', '分类包装', '材质', '是否配内托', '起订量\n(PCS)', '工艺', '单价', '备注')
CRAFT = '烫金、烫银、UV、击凹、击凸、压纹、覆膜等'


def sample_categories() -> list[CategoryRow]:
    return [
        CategoryRow(3, '礼盒类', '月饼礼盒', minimum_order=500, crafts=['烫金']),
        CategoryRow(4, '礼盒类', '茶叶礼盒', minimum_order=500),
        CategoryRow(6, '礼盒类', '酒类礼盒', minimum_order=500),
        CategoryRow(7, '礼盒类', '其它高端礼盒', minimum_order=500),
        CategoryRow(9, '彩盒类', '食品类包装盒', minimum_order=1000),
        CategoryRow(12, '彩盒类', '3C数码类包装盒', minimum_order=1000),
        CategoryRow(16, '画册类', '企业宣传画册', minimum_order=500),
    ]


def touch_image(path: Path, size=(800, 800)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', size, 'white').save(path)


def touch_set(folder: Path, count: int = 5, stem: str = '主图', size=(800, 800)) -> None:
    for index in range(1, count + 1):
        touch_image(folder / f'{stem}{index:02d}.jpg', size)


class SemanticsTests(unittest.TestCase):
    def test_strip_noise_drops_date_purpose_words_and_trailing_particle(self):
        self.assertEqual(strip_noise('2021.11.22-3c数码盒定制01'), '3c数码盒')
        self.assertEqual(strip_noise('2021.11.15主图03-02'), '')
        self.assertEqual(strip_noise('高端食品和定制主图'), '高端食品')
        self.assertEqual(strip_noise('画册主图02'), '画册')

    def test_extract_notes_keeps_the_users_own_instruction(self):
        clean, notes = extract_notes('彩盒详情页（使用时需更换产品信息处对应主图）')
        self.assertEqual(clean, '彩盒详情页')
        self.assertEqual(notes, ['使用时需更换产品信息处对应主图'])

    def test_extract_notes_is_empty_when_there_is_no_bracket(self):
        self.assertEqual(extract_notes('3C数码彩盒主图'), ('3C数码彩盒主图', []))

    def test_detect_role_considers_ancestor_folders(self):
        self.assertEqual(detect_role(['彩盒类图片', '彩盒详情页', 'images']), 'detail')
        self.assertEqual(detect_role(['画册类图片', '画册类详情页', 'images']), 'detail')
        self.assertEqual(detect_role(['彩盒类图片', '3C数码彩盒主图', '1']), 'main')

    def test_is_set_folder_only_matches_set_numbering(self):
        for name in ('1', '2', '第二套', '第 3 套'):
            self.assertTrue(is_set_folder(name), name)
        for name in ('3C数码彩盒主图', '画册类图片', 'images'):
            self.assertFalse(is_set_folder(name), name)


class MatchCategoryTests(unittest.TestCase):
    def setUp(self):
        self.categories = sample_categories()

    def test_specific_word_lands_exactly(self):
        match = match_category('茶叶盒', self.categories)
        self.assertEqual(match.confidence, 'exact')
        self.assertEqual(match.row.name, '茶叶礼盒')
        self.assertEqual(match.row.minimum_order, 500)

    def test_case_insensitive_for_latin_products(self):
        match = match_category('3c数码盒', self.categories)
        self.assertEqual(match.confidence, 'exact')
        self.assertEqual(match.row.name, '3C数码类包装盒')

    def test_form_word_only_is_likely_not_exact(self):
        match = match_category('高端礼盒', self.categories)
        self.assertEqual(match.confidence, 'likely')
        self.assertEqual(match.row.name, '其它高端礼盒')

    def test_tie_is_unclear_rather_than_guessed(self):
        match = match_category('创意礼盒', self.categories)
        self.assertEqual(match.confidence, 'unclear')
        self.assertIsNone(match.row)
        self.assertGreater(len(match.alternatives), 1)

    def test_unknown_label_says_what_it_matched(self):
        match = match_category('问道盒子', self.categories)
        self.assertEqual(match.confidence, 'unclear')
        self.assertIn('没有对应品类', match.reason)


class ResolveAcrossLabelsTests(unittest.TestCase):
    def setUp(self):
        self.categories = sample_categories()

    def test_file_name_beats_folder_when_it_names_a_real_category(self):
        """茶叶盒落在食品类包装彩盒里 —— 文件名说了算，因为报价口径不一样。"""
        match = resolve_across_labels(
            ['茶叶盒', '食品类包装彩盒', '彩盒类'], self.categories)
        self.assertEqual(match.row.name, '茶叶礼盒')
        self.assertEqual(match.row.minimum_order, 500)

    def test_folder_wins_when_file_name_is_only_a_form_word(self):
        """各类包装礼盒定不了品类，这时父目录名反而更具体。"""
        match = resolve_across_labels(
            ['各类包装礼盒', '食品类包装彩盒', '彩盒类'], self.categories)
        self.assertEqual(match.row.name, '食品类包装盒')
        self.assertEqual(match.row.minimum_order, 1000)

    def test_equivalent_names_are_not_a_conflict(self):
        """3c数码盒 和 3C数码彩盒 指向同一个品类，不该触发口径提示。"""
        match = resolve_across_labels(
            ['3c数码盒', '3c数码彩盒', '彩盒类'], self.categories)
        self.assertEqual(match.row.name, '3C数码类包装盒')
        self.assertEqual(match.confidence, 'exact')


class BuildPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_workbook(self) -> None:
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(HEADER)
        sheet.append(['礼盒类', '月饼礼盒', '根据需求定制', '根据需求可配', 500, CRAFT,
                      '具体需根据材质、规格、工艺、数量来定价', ''])
        sheet.append([None, '茶叶礼盒', None, None, 500, None, None, None])
        sheet.append(['彩盒类', '食品类包装盒', None, None, 1000, None, None, None])
        sheet.append([None, '3C数码类包装盒', None, None, 1000, None, None, None])
        sheet.append(['画册类', '企业宣传画册', None, None, 500, None, None, None])
        workbook.save(self.root / '包装定制基本参数.xlsx')

    def test_reads_forward_filled_major_column(self):
        self.write_workbook()
        plan = build_plan(self.root)
        by_name = {row.name: row for row in plan.categories}
        self.assertEqual(len(plan.categories), 5)
        # 大类列是合并单元格，只有第一行有值，要往下带
        self.assertEqual(by_name['茶叶礼盒'].major, '礼盒类')
        self.assertEqual(by_name['3C数码类包装盒'].major, '彩盒类')
        self.assertEqual(by_name['月饼礼盒'].crafts[0], '烫金')
        self.assertNotIn('覆膜等', by_name['月饼礼盒'].crafts)

    def test_splits_tea_box_out_of_food_carton_folder(self):
        """核心场景：同一个目录下的茶叶盒按茶叶礼盒的起订量走，并且要问用户。"""
        self.write_workbook()
        touch_set(self.root / '彩盒类图片/食品类包装彩盒/1', stem='各类包装礼盒定制')
        touch_set(self.root / '彩盒类图片/食品类包装彩盒/3', stem='茶叶盒定制')
        plan = build_plan(self.root)

        food = [item for item in plan.candidates if item.match.row
                and item.match.row.name == '食品类包装盒']
        tea = [item for item in plan.candidates if item.match.row
               and item.match.row.name == '茶叶礼盒']
        self.assertEqual(len(food), 1)
        self.assertEqual(len(tea), 1)
        self.assertEqual(food[0].minimum_order, 1000)
        self.assertEqual(tea[0].minimum_order, 500)
        # 拆了还不够，必须让人看见为什么拆
        self.assertTrue(any('口径' in question for question in tea[0].questions))
        self.assertIn('食品类包装彩盒/3', tea[0].main_sets[0].folder)

    def test_attaches_detail_page_to_nearby_category(self):
        self.write_workbook()
        touch_set(self.root / '画册类图片/1', stem='画册主图')
        touch_set(self.root / '画册类图片/画册类详情页/images', count=14,
                  stem='画册说明书折页详情页_', size=(750, 750))
        plan = build_plan(self.root)

        album = [item for item in plan.candidates
                 if item.match.row and item.match.row.name == '企业宣传画册']
        self.assertEqual(len(album), 1)
        self.assertEqual(len(album[0].detail_groups), 1)
        self.assertEqual(album[0].detail_image_count, 14)
        self.assertFalse(album[0].blocked)

    def test_ambiguous_detail_page_is_handed_back_instead_of_guessed(self):
        """彩盒详情页下面挂着多个品类，路径看不出归谁，只能问用户。"""
        self.write_workbook()
        touch_set(self.root / '彩盒类图片/3C数码彩盒主图/1', stem='数码盒定制')
        touch_set(self.root / '彩盒类图片/食品类包装彩盒/1', stem='食品礼盒定制')
        touch_set(self.root / '彩盒类图片/彩盒详情页（使用时需更换产品信息处对应主图）/images',
                  count=14, stem='2021.11_', size=(750, 750))
        plan = build_plan(self.root)

        self.assertEqual(len(plan.loose_groups), 1)
        self.assertEqual(plan.loose_groups[0].count, 14)
        self.assertTrue(any('请你指定归属' in question for question in plan.questions))

    def test_reports_categories_without_any_assets(self):
        self.write_workbook()
        touch_set(self.root / '画册类图片/1', stem='画册主图')
        plan = build_plan(self.root)
        self.assertTrue(any('没有素材' in question for question in plan.questions))

    def test_missing_workbook_does_not_crash_and_asks_for_parameters(self):
        touch_set(self.root / '彩盒类图片/3C数码彩盒主图/1', stem='数码盒定制')
        plan = build_plan(self.root)
        self.assertEqual(plan.categories, [])
        self.assertTrue(any('参数表' in question for question in plan.questions))
        self.assertEqual(len(plan.candidates), 1)

    def test_multiple_sets_are_one_candidate_and_get_asked_about(self):
        self.write_workbook()
        touch_set(self.root / '彩盒类图片/3C数码彩盒主图/1', stem='数码盒定制')
        touch_set(self.root / '彩盒类图片/3C数码彩盒主图/2', stem='数码盒第二套')
        plan = build_plan(self.root)
        self.assertEqual(len(plan.candidates), 1)
        self.assertEqual(len(plan.candidates[0].main_sets), 2)
        self.assertTrue(any('备选主图' in question for question in plan.candidates[0].questions))


if __name__ == '__main__':
    unittest.main()

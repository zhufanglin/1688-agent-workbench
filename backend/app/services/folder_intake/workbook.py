"""解析随文件夹一起上传的「基本参数」表。

这张表是上架资料的事实来源：起订量直接对应平台的 minimum_order，工艺对应属性，
材质和内托决定备注怎么写。原则是**只搬表里真写着的值**——表里没写的绝不编造，
缺什么就留给用户确认。

现实里表头不统一：有的写「分类包装」，有的写「品类」；有的叫「起订量(PCS)」，
有的叫「MOQ」。所以用别名匹配而不是写死列号。
"""

from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook

from .models import CategoryRow

# 一行里连一个可识别表头都没有，就不当表头。
HEADER_ALIASES = {
    'major': ('大类', '一级分类', '分类大类', '类目大类', '一级类目'),
    'name': ('分类包装', '品类', '子类', '商品分类', '包装分类', '分类'),
    'material': ('材质', '材料'),
    'has_insert': ('是否配内托', '配内托', '内托'),
    'minimum_order': ('起订量', 'moq', '最小起订量', '起订'),
    'crafts': ('工艺', '表面工艺', '印刷工艺'),
    'pricing': ('单价', '价格', '报价'),
    'note': ('备注', '说明'),
}

# 表头里能定性这一行是不是参数行的关键列。至少要认出其中一个。
ANCHOR_FIELDS = ('name', 'minimum_order')

WORKBOOK_SUFFIXES = ('.xlsx', '.xlsm')


def normalize_header(value) -> str:
    """把表头文字压成可比较的形式：去换行、去空格、统一小写。"""
    if value is None:
        return ''
    text = str(value)
    for blank in ('\n', '\r', '\t', ' ', '\u3000'):
        text = text.replace(blank, '')
    return text.strip().lower()


def build_column_map(header_row) -> dict[str, int]:
    """按别名把表头映射成列号。先到的别名优先，避免「分类」抢走「分类包装」。"""
    mapping: dict[str, int] = {}
    for index, cell in enumerate(header_row):
        key = normalize_header(cell)
        if not key:
            continue
        for field, aliases in HEADER_ALIASES.items():
            if field in mapping:
                continue
            if any(key == alias or key.startswith(alias) for alias in aliases):
                mapping[field] = index
    return mapping


def to_int(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.findall(r'\d+', str(value))
    return int(digits[0]) if digits else None


def split_crafts(value) -> list[str]:
    """工艺列是一串顿号分隔的词，末尾常带「等」。拆开并去掉虚词。"""
    if value is None:
        return []
    parts = re.split(r'[、,，/;；|]', str(value))
    cleaned = []
    for part in parts:
        word = part.strip().strip('等')
        if word:
            cleaned.append(word)
    return cleaned


def to_text(value) -> str:
    if value is None:
        return ''
    text = str(value).strip()
    return '' if text.lower() in ('none', 'nan') else text


def read_parameter_workbook(path) -> tuple[list[CategoryRow], str | None]:
    """读参数表，返回（品类行, 出错说明）。

    表里的小标题行、空行、合计行都不算品类行 —— 只有能对上一行真表头的才算。
    """
    path = Path(path)
    if not path.exists():
        return [], f'{path.name}: 文件不存在'
    try:
        workbook = load_workbook(path, data_only=True, read_only=True)
    except Exception as error:  # noqa: BLE001 - 用户上传的表什么样都有可能
        return [], f'{path.name}: 无法读取（{type(error).__name__}）'

    rows: list[CategoryRow] = []
    try:
        for sheet in workbook.worksheets:
            table = [list(row) for row in sheet.iter_rows(values_only=True)]
            if not table:
                continue
            header_index = None
            columns: dict[str, int] = {}
            for index, row in enumerate(table):
                candidate = build_column_map(row)
                if all(field in candidate for field in ANCHOR_FIELDS):
                    header_index, columns = index, candidate
                    break
            if header_index is None:
                continue

            last_major = ''
            for offset, row in enumerate(table[header_index + 1:], start=1):
                def cell(field: str) -> object:
                    position = columns.get(field)
                    if position is None or position >= len(row):
                        return None
                    return row[position]

                name = to_text(cell('name'))
                major = to_text(cell('major')) or last_major
                if not name:
                    # 大类还没出现名字前的空行，跳过；出现名字的就记住往下带。
                    if major:
                        last_major = major
                    continue
                last_major = major
                rows.append(CategoryRow(
                    row_number=header_index + 1 + offset,
                    major=major,
                    name=name,
                    material=to_text(cell('material')),
                    has_insert=to_text(cell('has_insert')),
                    minimum_order=to_int(cell('minimum_order')),
                    crafts=split_crafts(cell('crafts')),
                    pricing=to_text(cell('pricing')),
                    note=to_text(cell('note')),
                ))
    finally:
        workbook.close()

    if not rows:
        return [], f'{path.name}: 没找到参数行（需要同时认出「品类/分类包装」和「起订量」两列）'
    return rows, None


def find_workbook(root) -> Path | None:
    """在文件夹里找参数表。优先根目录，再退到一层子目录。"""
    root = Path(root)
    for pattern in ('*', '*/*'):
        for candidate in sorted(root.glob(pattern)):
            if candidate.is_file() and candidate.suffix.lower() in WORKBOOK_SUFFIXES:
                # 跳过 excel 打开时留下的临时文件
                if candidate.name.startswith('~$'):
                    continue
                return candidate
    return None

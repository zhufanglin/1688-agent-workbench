"""文件夹摄入：把一个「图片 + 参数表」的文件夹读成一份上架方案。

用法：

    from app.services.folder_intake import build_plan

    plan = build_plan(r'D:\\某个商品文件夹')
    for candidate in plan.candidates:
        print(candidate.display_name, candidate.minimum_order)

这个模块**只读不写**：它不下单、不上架、不调模型、不改任何文件。
它的产物是一份带置信度和待确认项的方案，用来在用户拍板前把事实摆清楚。
"""

from .models import (
    CONFIDENCE_EXACT,
    CONFIDENCE_LIKELY,
    CONFIDENCE_UNCLEAR,
    CONFIDENCE_WEAK,
    ROLE_DETAIL,
    ROLE_MAIN,
    AssetGroup,
    CategoryMatch,
    CategoryRow,
    ImageFacts,
    IntakePlan,
    ListingCandidate,
)
from .planner import build_plan, category_folder_of
from .scanner import scan_folder
from .semantics import match_category, resolve_across_labels
from .workbook import find_workbook, read_parameter_workbook

__all__ = [
    'AssetGroup',
    'CategoryMatch',
    'CategoryRow',
    'CONFIDENCE_EXACT',
    'CONFIDENCE_LIKELY',
    'CONFIDENCE_UNCLEAR',
    'CONFIDENCE_WEAK',
    'ImageFacts',
    'IntakePlan',
    'ListingCandidate',
    'ROLE_DETAIL',
    'ROLE_MAIN',
    'build_plan',
    'category_folder_of',
    'find_workbook',
    'match_category',
    'read_parameter_workbook',
    'resolve_across_labels',
    'scan_folder',
]

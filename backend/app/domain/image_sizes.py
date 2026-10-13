"""Exact pixel choices for the current Seedream image pipeline.

Project limits follow the Seedream 5.0 lite/4.5 pixel contract documented at
https://docs.byteplus.com/api/docs/ModelArk/1824121 . Legacy request aliases
remain read-compatible, but cannot be selected as new exact pixel sizes.
"""
import re
from math import gcd
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

LEGACY_SIZES = {'1024x1024':'2048x2048', '1536x1024':'2304x1536', '1024x1536':'1536x2304'}
RATIO_SIZES = {'1:1':'2048x2048','3:4':'1728x2304','4:3':'2304x1728',
               '16:9':'2560x1440','9:16':'1440x2560','3:2':'2496x1664','2:3':'1664x2496'}
DEFAULT_SIZES = {'main_images':'2048x2048','detail_images':'1728x2304','sku_images':'2048x2048'}


def validate_exact_size(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{1,4}x[1-9][0-9]{1,4}', value):
        raise ValueError('图片尺寸须为整数宽x高，例如 2048x2048')
    width, height = map(int, value.split('x'))
    if not 3686400 <= width * height <= 16777216 or not 1/16 <= width/height <= 16:
        raise ValueError('当前生图像素总数须为 3,686,400–16,777,216，宽高比须在 1:16–16:1；不会自动缩放')
    return value


ExactSize = Annotated[str, AfterValidator(validate_exact_size)]


class ImageSizeChoices(BaseModel):
    model_config = ConfigDict(extra='forbid')
    main_images: ExactSize | None = None
    detail_images: ExactSize | None = None
    sku_images: ExactSize | None = None
    slots: dict[str, ExactSize] = Field(default_factory=dict, max_length=40)

    @field_validator('slots')
    @classmethod
    def valid_slot_keys(cls, value):
        if any(not re.fullmatch(r'(?:main-[1-6]|detail-[1-8]|sku-[1-9][0-9]?)', key) for key in value):
            raise ValueError('单张尺寸须绑定 main-1…6、detail-1…8 或 sku-1…99')
        return value


def resolve_image_sizes(text: str, selected: dict | None) -> dict:
    result = ImageSizeChoices.model_validate(selected or {}).model_dump(exclude_none=True)
    groups = {'主图':'main_images','详情':'detail_images','详情图':'detail_images','sku':'sku_images','sku图':'sku_images'}
    pattern = r'main-[0-9]+|detail-[0-9]+|sku-[0-9]+|主图|详情图?|sku图?|所有图|全部图片|图片|生图'
    for clause in re.split(r'[，,。；;\n]', text):
        # Read the whole clause, including question/negation before a group name.
        if re.search(r'为什么|为何|怎么|合适吗|可以吗|[？?]|不要|不想|别用|不改|取消', clause):
            continue
        labels = []
        for match in re.finditer(pattern, clause, re.I):
            # “主图的图片尺寸” is still scoped to main images, not an all-images command.
            if (match.group() in {'图片', '生图'} and labels
                    and (labels[-1].group().lower() in groups or '-' in labels[-1].group())
                    and re.fullmatch(r'\s*(?:的|生成的|输出的|所需的)?\s*', clause[labels[-1].end():match.start()])):
                continue
            labels.append(match)
        shared = []
        for index, match in enumerate(labels):
            label = match.group().lower()
            instruction = clause[match.end():labels[index+1].start() if index+1 < len(labels) else len(clause)]
            if re.fullmatch(r'\s*(?:和|与|及|、|还有|以及)?\s*', instruction):
                shared.append(label)
                continue
            pixels = re.search(r'([0-9]{2,5})\s*[xX×*]\s*([0-9]{2,5})', instruction)
            if pixels and re.match(r'\s*(?:厘米|毫米|cm|mm|米)', instruction[pixels.end():], re.I):
                shared = []
                continue
            ratio = re.search(r'(?<![0-9])(1:1|3:4|4:3|16:9|9:16|3:2|2:3)(?![0-9])', instruction.replace('：', ':'))
            value = f'{pixels[1]}x{pixels[2]}' if pixels else RATIO_SIZES.get(ratio[1]) if ratio else None
            if value is None:
                value = next((RATIO_SIZES[r] for word,r in [('方图','1:1'),('正方形','1:1'),('竖图','3:4'),('横图','3:2')] if word in instruction), None)
            targets, shared = [*shared, label], []
            if value is None:
                continue
            validate_exact_size(value)
            for target in targets:
                if '-' in target:
                    result['slots'][target] = value
                else:
                    affected = [groups[target]] if target in groups else list(DEFAULT_SIZES)
                    result.update({group:value for group in affected})
                    prefixes = tuple(group.split('_')[0] + '-' for group in affected)
                    # A later explicit group/all command supersedes earlier single-slot choices.
                    result['slots'] = {key:size for key,size in result['slots'].items() if not key.startswith(prefixes)}
    checked = ImageSizeChoices.model_validate(result).model_dump(exclude_none=True)
    return {key:value for key,value in checked.items() if value}


def aspect_ratio(size: str) -> str:
    width,height = map(int, size.split('x'))
    divisor = gcd(width,height)
    return f'{width//divisor}:{height//divisor}'


def apply_plan_sizes(plan: dict, choices: dict | None) -> None:
    settings = ImageSizeChoices.model_validate(choices or {}).model_dump(exclude_none=True)
    for group, default in DEFAULT_SIZES.items():
        for slot in plan.get(group, []):
            size = settings.get('slots', {}).get(slot['slot_key']) or settings.get(group) or default
            slot['generation_size'] = size
            slot['target_aspect_ratio'] = aspect_ratio(size)


def validate_request_size(value: str) -> str:
    # Do not reinterpret already-approved legacy request payloads.
    return value if isinstance(value,str) and value in LEGACY_SIZES else validate_exact_size(value)

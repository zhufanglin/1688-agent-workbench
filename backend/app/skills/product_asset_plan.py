from typing import Literal

from pydantic import BaseModel, Field

NAME = "product_asset_plan"
TITLE = "规划商品素材"
VERSION = "1.0.0"
RISK_LEVEL = "medium"
DEFAULT_MODEL_MODE = "manual-glm"
INSTRUCTIONS = "规划 6 张主图、8 张详情图和 SKU 图，优先复用、排版或编辑真实素材，不要求全部生图。只返回 JSON。"


class Input(BaseModel):
    product: dict
    sku_values: list[str] = []


class AssetSlot(BaseModel):
    slot_key: str
    purpose: str
    source_strategy: Literal["generate", "edit", "layout", "reuse"]
    prompt_brief: str


class Output(BaseModel):
    main_images: list[AssetSlot] = Field(min_length=6, max_length=6)
    detail_images: list[AssetSlot] = Field(min_length=8, max_length=8)
    sku_images: list[AssetSlot]


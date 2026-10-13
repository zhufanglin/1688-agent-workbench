from pydantic import BaseModel, Field

NAME = "purchase_list_prepare"
TITLE = "整理采购清单"
VERSION = "1.0.0"
RISK_LEVEL = "medium"
DEFAULT_MODEL_MODE = "manual-glm"
INSTRUCTIONS = "整理采购清单和约束，缺失值必须列出；不得创建采购单、联系供应商或付款。missing_fields 必须使用中文名称，禁止使用英文键名。只返回 JSON。"


class Input(BaseModel):
    items: list[dict] = Field(min_length=1)
    requirements: dict = {}


class Output(BaseModel):
    items: list[dict]
    quantity_summary: dict
    target_price: dict
    supplier_constraints: list[str]
    missing_fields: list[str] = Field(
        description="必须使用中文名称，禁止使用英文键名。"
    )


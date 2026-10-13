from pydantic import BaseModel, Field, model_validator

NAME = "product_data_prepare"
TITLE = "整理商品资料"
VERSION = "1.0.0"
RISK_LEVEL = "low"
DEFAULT_MODEL_MODE = "manual-glm"
INSTRUCTIONS = "把商品原始资料标准化，保留证据并明确缺失字段。不要猜测无法从资料确认的事实。missing_fields 必须使用中文名称（例如「材质」「品牌」「尺寸」），禁止使用英文键名。只返回 JSON。"


class Input(BaseModel):
    text: str | None = None
    file_ids: list[str] = []
    existing_data: dict = {}

    @model_validator(mode="after")
    def require_source(self):
        if not self.text and not self.file_ids and not self.existing_data:
            raise ValueError("at least one product source is required")
        return self


class Output(BaseModel):
    product: dict
    attributes: dict
    evidence: list[str]
    missing_fields: list[str] = Field(
        description="必须使用中文名称（例如「材质」「品牌」「尺寸」），禁止使用英文键名。"
    )


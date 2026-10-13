from pydantic import BaseModel, Field

NAME = "listing_draft_prepare"
TITLE = "准备上架草稿"
VERSION = "1.0.0"
RISK_LEVEL = "medium"
DEFAULT_MODEL_MODE = "manual-glm"
INSTRUCTIONS = "生成可人工审核的 1688 商品上架草稿，标明合规风险；不得发布或写入店铺。只返回 JSON。"


class Input(BaseModel):
    product: dict
    requirements: str | None = None


class Output(BaseModel):
    title: str = Field(min_length=1)
    selling_points: list[str]
    description_sections: list[dict]
    compliance_warnings: list[str]


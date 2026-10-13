from pydantic import BaseModel, Field

NAME = "supplier_compare"
TITLE = "比较供应商"
VERSION = "1.0.0"
RISK_LEVEL = "low"
DEFAULT_MODEL_MODE = "manual-glm"
INSTRUCTIONS = "按用户条件比较供应商，区分事实、评分和风险，不联系供应商、不下采购单。只返回 JSON。"


class Input(BaseModel):
    suppliers: list[dict] = Field(min_length=2)
    requirements: dict = {}


class Output(BaseModel):
    dimensions: list[str]
    suppliers: list[dict]
    scores: list[dict]
    risks: list[str]
    recommendation: str


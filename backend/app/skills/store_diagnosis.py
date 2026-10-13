from typing import Literal

from pydantic import BaseModel

NAME = "store_diagnosis"
TITLE = "诊断店铺状态"
VERSION = "1.0.0"
RISK_LEVEL = "low"
DEFAULT_MODEL_MODE = "manual-glm"
INSTRUCTIONS = "根据给定指标诊断店铺问题，每项结论都需要证据，不修改任何店铺设置。只返回 JSON。"


class Input(BaseModel):
    metrics: dict
    context: dict = {}


class Output(BaseModel):
    findings: list[dict]
    severity: Literal["low", "medium", "high", "critical"]
    evidence: list[str]
    recommended_actions: list[str]


from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.enums import ModelMode


ReasoningEffort = Literal["low", "medium", "high", "xhigh", "max", "ultra"]


class UsageBreakdown(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0


class ToolCall(BaseModel):
    """模型这一轮**要调用的工具**（归一化形状，与厂商无关）。

    `arguments` 刻意保持**原始字符串**：模型给的是一段 JSON 文本，
    解析与校验归 `agent_tools` 管 —— 这一层不替模型"猜"参数。
    """

    id: str
    name: str
    arguments: str = ""


class ModelRunRequest(BaseModel):
    conversation_id: str
    task_run_id: str | None = None
    skill_run_id: str | None = None
    model_mode: ModelMode
    reasoning_effort: ReasoningEffort = "low"
    input_items: list[dict[str, Any]] = Field(min_length=1)
    safety_identifier: str = Field(min_length=1)
    #: 交给模型的工具清单（厂商无关形状：name/description/parameters）。
    #: 空 = 这一轮不提供工具（今天的行为一字不变）。
    tools: list[dict[str, Any]] = Field(default_factory=list)


class ModelRunResult(BaseModel):
    response_id: str
    model: str
    output_text: str
    usage: UsageBreakdown
    latency_ms: int
    raw_status: str
    #: 模型这一轮要调的工具。非空时 `output_text` 通常是空的 —— 它把话留到拿到工具结果之后说。
    tool_calls: list[ToolCall] = Field(default_factory=list)


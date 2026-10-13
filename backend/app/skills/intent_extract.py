from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.agent_schemas import AgentIntent
from app.domain.enums import ModelMode
from app.domain.schemas import ModelRunRequest

NAME = "intent_extract"
TITLE = "识别任务意图"
VERSION = "1.0.0"
RISK_LEVEL = "low"
DEFAULT_MODEL_MODE = "manual-glm"
ROUTABLE_WORKFLOWS = (
    "product_data_workflow：整理 / 准备某商品的基础资料（材质、品牌、尺寸、规格等）",
    "supplier_compare_workflow：对比并挑选合适的供应商（按价格、起订量、交期、资质等比较）",
    "purchase_list_workflow：编制采购清单（商品、数量、目标价格、供应商约束等）",
    "store_diagnosis_workflow：店铺经营状况诊断（商品资料完整度、询盘响应、类目覆盖等）",
)
_INSTRUCTIONS_BASE = (
    "你是一个 1688 电商业务 Agent 的意图识别模块。你的任务是理解用户想做什么，"
    "判断能否交给已有工作流执行，并提取关键信息和缺失信息。"
    "不要执行外部动作，只返回符合给定 schema 的 JSON。\n"
    "goal、entities 的键名以及 missing_fields 必须使用中文命名"
    "（例如「目标采购量」「发货地址」「材质」「品牌」），"
    "禁止使用英文单词、snake_case 或 camelCase 键名。"
)
_INSTRUCTIONS_ROUTING = (
    "当用户请求可以交给某个工作流执行时，suggested_skill 必须填写该工作流的 key"
    "（例如 product_data_workflow），不要填单个技能名或自由文本；"
    "当没有匹配的可路由工作流时，suggested_skill 填 null。"
    "尽量宽松匹配：即使用户表述不精确，只要业务目标接近某个工作流就应该路由过去。"
)
_INSTRUCTIONS_CONTEXT = (
    "用户输入是一个 JSON 对象：text 是当前这条消息；history 字段（可能为空）按时间顺序包含"
    "此前的对话轮次原文；previous_summary 字段（可能为空）是上一轮工作流完成后的结果摘要。"
    "用户常会用「它」「这家」「刚才那个」「上次那个」等指代延续上一轮的内容，"
    "请先结合 history 与 previous_summary 还原指代的实际对象，再判断："
    "若延续请求仍属于某个可路由工作流就照常填对应 key，否则填 null。\n"
)
_INSTRUCTIONS_EXAMPLES = (
    "示例：\n"
    '- 用户说"帮我整理这个保温杯的资料" → suggested_skill="product_data_workflow"\n'
    '- 用户说"比较几家不锈钢供应商" → suggested_skill="supplier_compare_workflow"\n'
    '- 用户说"做一份采购清单" → suggested_skill="purchase_list_workflow"\n'
    '- 用户说"看看我店铺经营得怎么样" → suggested_skill="store_diagnosis_workflow"\n'
    "- 上一轮整理过保温杯资料，用户接着问“顺便对比下供应商”"
    ' → 结合 previous_summary 判断为继续业务，suggested_skill="supplier_compare_workflow"\n'
    '- 用户说"你好"/"你是谁" → suggested_skill=null, goal="用户在打招呼"'
)
INSTRUCTIONS = (
    f"{_INSTRUCTIONS_BASE}\n{_INSTRUCTIONS_ROUTING}\n{_INSTRUCTIONS_CONTEXT}可路由工作流：\n"
    + "\n".join(f"- {item}" for item in ROUTABLE_WORKFLOWS)
    + f"\n{_INSTRUCTIONS_EXAMPLES}"
)


class Input(BaseModel):
    text: str = Field(min_length=1)
    scene: Literal["manufacturing", "sourcing", "general"] | None = None
    history: list[dict[str, str]] | None = Field(
        default=None,
        description=(
            "按时间顺序排列的最近对话轮次（不含本条消息），每项形如"
            '{"role": "user"/"assistant", "content": "消息正文"}，用于理解延续性请求。'
        ),
    )
    previous_summary: str | None = Field(
        default=None,
        description=(
            "上一轮业务工作流完成后的结果摘要（文本），"
            "当用户用「它」「刚才那个」等指代时用于还原所指内容。"
        ),
    )


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: Literal["manufacturing", "sourcing", "general"]
    goal: str = Field(min_length=1)
    entities: dict
    missing_fields: list[str] = Field(
        description=(
            "必须使用中文名称（例如「目标采购量」「发货地址」「材质」），"
            "禁止使用英文单词、snake_case 或 camelCase 键名。"
        )
    )
    suggested_skill: str | None = Field(
        default=None,
        description=(
            "必须是可路由工作流 key（product_data_workflow、supplier_compare_workflow、"
            "purchase_list_workflow、store_diagnosis_workflow）之一，不能是单个技能名；"
            "用户请求可被某工作流执行时填写，否则填 null。"
        ),
    )


def build_intent_request(
    *,
    conversation_id: str,
    content: str,
    safety_identifier: str,
    history: list[dict[str, str]] | None = None,
    previous_summary: str | None = None,
) -> ModelRunRequest:
    """Build the fixed GLM request used only for intent extraction."""
    schema_json = json.dumps(Output.model_json_schema(), ensure_ascii=False)
    return ModelRunRequest(
        conversation_id=conversation_id,
        model_mode=ModelMode.MANUAL_GLM,
        reasoning_effort="low",
        input_items=[
            {
                "role": "system",
                "content": f"{INSTRUCTIONS}\n输出 JSON schema：{schema_json}",
            },
            {
                "role": "user",
                "content": Input(
                    text=content,
                    history=history or None,
                    previous_summary=previous_summary or None,
                ).model_dump_json(),
            },
        ],
        safety_identifier=safety_identifier,
    )


def parse_intent_output(output_text: str) -> AgentIntent:
    """Validate model output before any suggested Skill reaches routing code."""
    output = Output.model_validate_json(output_text)
    return AgentIntent.model_validate(output.model_dump(mode="json"))

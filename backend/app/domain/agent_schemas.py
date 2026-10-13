from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import ModelMode
from app.domain.schemas import ReasoningEffort


AgentScenario = Literal["manufacturing", "sourcing", "general"]
AgentStepStatus = Literal[
    "queued",
    "running",
    "waiting_confirmation",
    "completed",
    "failed",
    "failed_retryable",
    "possibly_billed",
    "needs_attention",
    "interrupted",
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentIntent(_StrictModel):
    scenario: AgentScenario
    goal: str = Field(min_length=1)
    entities: dict[str, Any] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    suggested_skill: str | None = None


class AgentStepState(_StrictModel):
    step_key: str = Field(min_length=1)
    skill_name: str = Field(min_length=1)
    status: AgentStepStatus
    input: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1)


class AgentState(_StrictModel):
    """The fixed, JSON-compatible state persisted in ``Task.input_json``."""

    goal: str = Field(min_length=1)
    scenario: AgentScenario
    entities: dict[str, Any] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    workflow_key: str = Field(min_length=1)
    steps: list[AgentStepState] = Field(default_factory=list)
    next_step_index: int = Field(default=0, ge=0)


class AgentTurnResult(BaseModel):
    """Result envelope shared by the orchestrator and its API adapter."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    task: Any | None = None
    workflow_key: str | None = None
    executed_steps: list[str] = Field(default_factory=list)
    agent_state: AgentState | None = None
    message: Any | None = None
    confirmation: Any | None = None
    needs_clarification: bool = False


class AgentMessageRequest(_StrictModel):
    """Validated HTTP payload for a persisted Agent conversation turn."""

    content: str = Field(min_length=1)
    model_mode: ModelMode
    reasoning_effort: ReasoningEffort = "low"

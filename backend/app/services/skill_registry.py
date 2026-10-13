from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import import_module

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.domain.enums import ModelMode, RiskLevel, RunStatus
from app.domain.models import SkillRun, Task, TaskRun
from app.domain.schemas import ModelRunRequest
from app.repositories.tasks import TaskRepository


class UnknownSkillError(LookupError):
    pass


class InvalidSkillOutput(ValueError):
    def __init__(self, message: str, failure: dict | None = None) -> None:
        super().__init__(message)
        self.failure = failure


class DedicatedSkillHandlerRequired(RuntimeError):
    pass


class SkillContext(BaseModel):
    user_id: str
    conversation_id: str | None
    safety_identifier: str
    model_mode: ModelMode | None = None
    reasoning_effort: str = "low"


class SkillRunResult(BaseModel):
    skill_run_id: str
    task_id: str
    status: RunStatus
    output: dict | None
    confirmation_request_id: str | None = None


AGENT_EXECUTION_METADATA_KEY = "_agent_execution"


class AgentExecutionMetadata(BaseModel):
    """Backend-owned identity that binds a SkillRun to one persisted Agent step."""

    model_config = ConfigDict(extra="forbid")

    step_key: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    skill_version: str = Field(min_length=1)


@dataclass(frozen=True)
class SkillDefinition:
    name: str
    title: str
    version: str
    risk_level: RiskLevel
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    default_model_mode: ModelMode
    instructions: str
    handler_type: str = "text"


class SkillRegistry:
    def __init__(self) -> None:
        self._definitions: dict[str, SkillDefinition] = {}

    def register(self, definition: SkillDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"duplicate skill: {definition.name}")
        self._definitions[definition.name] = definition

    def get(self, name: str) -> SkillDefinition:
        try:
            return self._definitions[name]
        except KeyError as error:
            raise UnknownSkillError(f"unknown skill: {name}") from error

    def names(self) -> list[str]:
        return sorted(self._definitions)

    def has(self, name: str) -> bool:
        """Return whether ``name`` is explicitly registered."""
        return name in self._definitions


SKILL_MODULES = (
    "intent_extract",
    "product_data_prepare",
    "listing_draft_prepare",
    "supplier_compare",
    "purchase_list_prepare",
    "store_diagnosis",
    "product_asset_plan",
    "product_image_generate",
)


def create_default_registry() -> SkillRegistry:
    registry = SkillRegistry()
    for module_name in SKILL_MODULES:
        module = import_module(f"app.skills.{module_name}")
        registry.register(
            SkillDefinition(
                name=module.NAME,
                title=module.TITLE,
                version=module.VERSION,
                risk_level=RiskLevel(module.RISK_LEVEL),
                input_model=module.Input,
                output_model=module.Output,
                default_model_mode=ModelMode(module.DEFAULT_MODEL_MODE),
                instructions=module.INSTRUCTIONS,
                handler_type=getattr(module, "HANDLER_TYPE", "text"),
            )
        )
    return registry


class SkillExecutor:
    def __init__(self, session: Session, registry: SkillRegistry, model_gateway) -> None:
        self.session = session
        self.registry = registry
        self.model_gateway = model_gateway

    def execute(
        self,
        skill_name: str,
        context: SkillContext,
        payload: dict,
    ) -> SkillRunResult:
        definition = self.registry.get(skill_name)
        if definition.handler_type != "text":
            raise DedicatedSkillHandlerRequired(
                f"{skill_name} must run through the {definition.handler_type} service"
            )
        validated_input = definition.input_model.model_validate(payload)
        task_repository = TaskRepository(self.session)
        task = task_repository.create(
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            title=definition.title,
            skill_name=definition.name,
            input_data=validated_input.model_dump(mode="json"),
        )
        task_run = task_repository.start_run(task.id)
        try:
            result = self.execute_in_task(
                skill_name,
                context,
                payload,
                task=task,
                task_run=task_run,
            )
        except InvalidSkillOutput as error:
            task_repository.finish_run(
                task_run.id,
                RunStatus.FAILED,
                error=error.failure or {"code": "invalid_skill_output"},
            )
            self.session.commit()
            raise
        except Exception:
            task_repository.finish_run(
                task_run.id,
                RunStatus.FAILED,
                error={"code": "skill_execution_failed"},
            )
            self.session.commit()
            raise

        task_repository.finish_run(task_run.id, RunStatus.COMPLETED, output=result.output)
        self.session.commit()
        return result

    def execute_in_task(
        self,
        skill_name: str,
        context: SkillContext,
        payload: dict,
        *,
        task: Task,
        task_run: TaskRun,
        agent_execution_metadata: AgentExecutionMetadata | dict | None = None,
    ) -> SkillRunResult:
        definition = self.registry.get(skill_name)
        if definition.handler_type != "text":
            raise DedicatedSkillHandlerRequired(
                f"{skill_name} must run through the {definition.handler_type} service"
            )
        validated_input = definition.input_model.model_validate(payload)
        metadata = (
            AgentExecutionMetadata.model_validate(agent_execution_metadata)
            if agent_execution_metadata is not None
            else None
        )
        if metadata is not None and metadata.skill_version != definition.version:
            raise ValueError(
                f"Agent metadata version {metadata.skill_version} does not match "
                f"{definition.name} version {definition.version}"
            )
        # Preserve the caller's validated business payload for exact Agent-step
        # evidence matching; defaults added for the model are not fabricated input.
        persisted_input = validated_input.model_dump(mode="json", exclude_unset=True)
        if metadata is not None:
            persisted_input[AGENT_EXECUTION_METADATA_KEY] = metadata.model_dump(mode="json")
        task_repository = TaskRepository(self.session)
        task_run = task_repository.get_run_for_task(task.id, task_run.id)
        if task_run.status != RunStatus.RUNNING:
            raise ValueError(f"task run {task_run.id} is not running")
        skill_run = SkillRun(
            task_run_id=task_run.id,
            skill_name=definition.name,
            skill_version=definition.version,
            risk_level=definition.risk_level,
            input_json=persisted_input,
            status=RunStatus.RUNNING,
        )
        self.session.add(skill_run)
        self.session.flush()

        model_mode = context.model_mode or definition.default_model_mode
        schema_json = json.dumps(definition.output_model.model_json_schema(), ensure_ascii=False)
        try:
            response = self.model_gateway.run(
                ModelRunRequest(
                    conversation_id=context.conversation_id or task.id,
                    task_run_id=task_run.id,
                    skill_run_id=skill_run.id,
                    model_mode=model_mode,
                    reasoning_effort=context.reasoning_effort,
                    input_items=[
                        {
                            "role": "system",
                            "content": f"{definition.instructions}\n输出 JSON schema：{schema_json}",
                        },
                        {
                            "role": "user",
                            "content": validated_input.model_dump_json(),
                        },
                    ],
                    safety_identifier=context.safety_identifier,
                )
            )
            output = definition.output_model.model_validate_json(response.output_text)
        except ValidationError as error:
            failure = {"code": "invalid_skill_output", "message": str(error)}
            skill_run.status = RunStatus.FAILED
            self.session.flush()
            raise InvalidSkillOutput(
                f"invalid output for {definition.name}",
                failure,
            ) from error
        except Exception:
            skill_run.status = RunStatus.FAILED
            self.session.flush()
            raise

        output_data = output.model_dump(mode="json")
        skill_run.output_json = output_data
        skill_run.status = RunStatus.COMPLETED
        self.session.flush()
        return SkillRunResult(
            skill_run_id=skill_run.id,
            task_id=task.id,
            status=RunStatus.COMPLETED,
            output=output_data,
        )

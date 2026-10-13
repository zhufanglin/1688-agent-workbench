from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.agent_schemas import AgentStepState
from app.domain.enums import ConfirmationStatus, RunStatus
from app.domain.models import ConfirmationRequest, SkillRun, Task, TaskRun
from app.services.image_service import ImageGenerateRequest, ImageResponsePersistenceError
from app.services.skill_registry import AGENT_EXECUTION_METADATA_KEY, SkillRegistry


class ImageApprovalRequired(PermissionError):
    pass


class ImageCallBeforeResponseError(RuntimeError):
    def __init__(self, error: Exception, *, retryable: bool) -> None:
        super().__init__(str(error))
        self.retryable = retryable


class ImageExecutionClaimInFlight(RuntimeError):
    def __init__(self, claim_task_run_id: str) -> None:
        super().__init__("an image execution claim is already in flight")
        self.claim_task_run_id = claim_task_run_id
        self.response_id = None


IMAGE_EXECUTION_CLAIM_KEY = "_agent_image_execution_claim"


class AgentImageHandler:
    """Own the non-text preparation and execution boundary for Agent image steps."""

    def __init__(
        self,
        session: Session,
        image_service=None,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self.session = session
        self.image_service = image_service
        self.skill_registry = skill_registry

    def prepare_step_input(
        self,
        task: Task,
        step: AgentStepState,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Resolve exactly one paid image request from the persisted asset plan."""
        if step.skill_name != "product_image_generate":
            return payload

        if isinstance(payload.get("slot_key"), str) and isinstance(payload.get("prompt"), str):
            candidate = {
                "task_id": task.id,
                "slot_key": payload["slot_key"],
                "prompt": payload["prompt"],
                "size": payload.get("size", "1024x1024"),
                "quality": payload.get("quality", "medium"),
                "reference_file_ids": payload.get("reference_file_ids", []),
            }
        else:
            candidate = self._first_generatable_slot(task.id, payload)

        if self.skill_registry is None:
            from app.skills.product_image_generate import Input

            return Input.model_validate(candidate).model_dump(mode="json")
        definition = self.skill_registry.get(step.skill_name)
        return definition.input_model.model_validate(candidate).model_dump(mode="json")

    @staticmethod
    def slot_idempotency_key(step: AgentStepState, step_input: dict[str, Any]) -> str:
        slot_key = step_input.get("slot_key")
        return f"{step.idempotency_key}:{slot_key}" if slot_key else step.idempotency_key

    def consume_approved_confirmation(
        self,
        task: Task,
        step: AgentStepState,
        *,
        actor_id: str,
    ) -> ConfirmationRequest:
        confirmation = self._matching_approved_confirmation(task, step, actor_id=actor_id)
        payload = dict(confirmation.payload_json or {})
        payload["consumed_by_step"] = step.step_key
        payload["consumed_idempotency_key"] = self.slot_idempotency_key(step, step.input)
        confirmation.payload_json = payload
        self.session.flush()
        return confirmation

    def generate_step(
        self,
        task: Task,
        task_run: TaskRun,
        step: AgentStepState,
        actor_id: str,
    ) -> dict:
        """Generate one approved slot without entering the text Skill executor."""
        confirmation = self._matching_approved_confirmation(task, step, actor_id=actor_id)
        expected_slot_key = self.slot_idempotency_key(step, step.input)
        if confirmation.payload_json.get("consumed_by_step") != step.step_key:
            raise ImageApprovalRequired("the approved image confirmation was not consumed")
        if confirmation.payload_json.get("consumed_idempotency_key") != expected_slot_key:
            raise ImageApprovalRequired("the consumed image approval does not match this slot")
        if self.image_service is None or self.skill_registry is None:
            raise RuntimeError("the Agent image handler is not configured for generation")
        if task.user_id != actor_id:
            raise ImageApprovalRequired("the approved image task belongs to another user")
        if task_run.task_id != task.id or task_run.status != RunStatus.RUNNING:
            raise ValueError("image generation requires the active TaskRun")

        definition = self.skill_registry.get(step.skill_name)
        validated_input = definition.input_model.model_validate(step.input)
        persisted_input = validated_input.model_dump(mode="json", exclude_unset=True)
        persisted_input[AGENT_EXECUTION_METADATA_KEY] = {
            "step_key": step.step_key,
            "idempotency_key": step.idempotency_key,
            "skill_version": definition.version,
        }
        persisted_input[IMAGE_EXECUTION_CLAIM_KEY] = {
            "slot_idempotency_key": expected_slot_key,
            "task_run_attempt": task_run.attempt,
        }
        existing_output = self._existing_claim_output_or_stop(
            task,
            task_run,
            expected_slot_key,
        )
        if existing_output is not None:
            return existing_output
        claim_id = self._claim_id(task.id, task_run.attempt, expected_slot_key)
        skill_run = SkillRun(
            id=claim_id,
            task_run_id=task_run.id,
            skill_name=definition.name,
            skill_version=definition.version,
            risk_level=definition.risk_level,
            input_json=persisted_input,
            status=RunStatus.RUNNING,
        )
        self.session.add(skill_run)
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            winner = self.session.get(SkillRun, claim_id)
            if winner is None:
                raise RuntimeError("image claim collision has no persisted winner")
            if winner.status == RunStatus.COMPLETED and winner.output_json:
                return dict(winner.output_json)
            raise ImageExecutionClaimInFlight(winner.task_run_id)

        request_data = validated_input.model_dump(mode="json")
        response_received = False
        try:
            result = self.image_service.generate(
                ImageGenerateRequest(**request_data),
                actor_id=actor_id,
                task_run_id=task_run.id,
            )
            response_received = True
            output = definition.output_model.model_validate(
                result.model_dump(mode="json")
            ).model_dump(mode="json")
            output["slot_idempotency_key"] = expected_slot_key
            skill_run.output_json = output
            skill_run.status = RunStatus.COMPLETED
            self.session.flush()
        except ImageResponsePersistenceError:
            raise
        except Exception as error:
            if response_received:
                raise ImageResponsePersistenceError(
                    f"image response received but downstream persistence failed: {error}"
                ) from error
            skill_run.status = RunStatus.FAILED
            self.session.flush()
            raise ImageCallBeforeResponseError(
                error,
                retryable=self.image_service.is_retryable_error(error),
            ) from error
        return output

    def _existing_claim_output_or_stop(
        self,
        task: Task,
        task_run: TaskRun,
        slot_idempotency_key: str,
    ) -> dict | None:
        statement = (
            select(SkillRun, TaskRun)
            .join(TaskRun, SkillRun.task_run_id == TaskRun.id)
            .where(
                TaskRun.task_id == task.id,
                SkillRun.skill_name == "product_image_generate",
            )
            .order_by(TaskRun.attempt.desc())
        )
        for claim, claim_run in self.session.execute(statement):
            metadata = (claim.input_json or {}).get(IMAGE_EXECUTION_CLAIM_KEY)
            if not isinstance(metadata, dict):
                continue
            if metadata.get("slot_idempotency_key") != slot_idempotency_key:
                continue
            if claim.status == RunStatus.COMPLETED and claim.output_json:
                return dict(claim.output_json)
            if claim.status == RunStatus.RUNNING:
                raise ImageExecutionClaimInFlight(claim.task_run_id)
            if claim_run.attempt >= task_run.attempt:
                raise ImageExecutionClaimInFlight(claim.task_run_id)
        return None

    @staticmethod
    def _claim_id(task_id: str, task_run_attempt: int, slot_idempotency_key: str) -> str:
        material = "\0".join(
            ("agent-image-claim", task_id, str(task_run_attempt), slot_idempotency_key)
        )
        return str(uuid5(NAMESPACE_URL, material))

    def _matching_approved_confirmation(
        self,
        task: Task,
        step: AgentStepState,
        *,
        actor_id: str,
    ) -> ConfirmationRequest:
        if task.user_id != actor_id:
            raise ImageApprovalRequired("the image task belongs to another user")
        statement = (
            select(ConfirmationRequest)
            .where(
                ConfirmationRequest.task_id == task.id,
                ConfirmationRequest.action_type == "generate_paid_assets",
                ConfirmationRequest.status == ConfirmationStatus.APPROVED,
                ConfirmationRequest.resolved_by == actor_id,
            )
            .order_by(ConfirmationRequest.created_at.desc(), ConfirmationRequest.id.desc())
        )
        matches = []
        for confirmation in self.session.scalars(statement):
            payload = confirmation.payload_json or {}
            if (
                payload.get("step_key") == step.step_key
                and payload.get("idempotency_key") == step.idempotency_key
                and payload.get("slot_idempotency_key")
                == self.slot_idempotency_key(step, step.input)
                and payload.get("input") == step.input
            ):
                matches.append(confirmation)
        if len(matches) != 1:
            raise ImageApprovalRequired("one matching approved image confirmation is required")
        return matches[0]

    @staticmethod
    def _first_generatable_slot(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        for group_name, size in (
            ("main_images", "1024x1024"),
            ("detail_images", "1024x1536"),
            ("sku_images", "1024x1024"),
        ):
            slots = payload.get(group_name, [])
            if not isinstance(slots, list):
                continue
            for slot in slots:
                if not isinstance(slot, dict):
                    continue
                if slot.get("source_strategy") not in {"generate", "edit"}:
                    continue
                return {
                    "task_id": task_id,
                    "slot_key": slot.get("slot_key"),
                    "prompt": slot.get("prompt_brief"),
                    "size": size,
                    "quality": "medium",
                    "reference_file_ids": slot.get("reference_file_ids", []),
                }
        raise ValueError("the asset plan has no generatable image slot")

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.domain.enums import ConfirmationStatus, RiskLevel, TaskStatus
from app.domain.models import AuditLog, ConfirmationRequest, Task, utc_now
from app.repositories.confirmations import ConfirmationRepository
from app.repositories.tasks import TaskRepository


ConfirmationCommand = Literal["approve", "reject"]
_REJECT_PREFIX = "拒绝执行："


def parse_confirmation_command(content: str) -> ConfirmationCommand | None:
    """Recognize only the literal chat commands allowed to resolve a confirmation."""
    normalized = content.strip()
    if normalized == "确认执行":
        return "approve"
    if normalized.startswith(_REJECT_PREFIX) and normalized[len(_REJECT_PREFIX):].strip():
        return "reject"
    return None


def parse_rejection_reason(content: str) -> str | None:
    """Extract the reason only after ``parse_confirmation_command`` accepted rejection."""
    if parse_confirmation_command(content) != "reject":
        return None
    return content.strip()[len(_REJECT_PREFIX):].strip()


class ConfirmationError(RuntimeError):
    pass


class ConfirmationNotFound(ConfirmationError):
    pass


class ConfirmationVersionConflict(ConfirmationError):
    pass


class ConfirmationExpired(ConfirmationError):
    pass


class ConfirmationMissingInformation(ConfirmationError):
    pass


class ConfirmationResolution(BaseModel):
    id: str
    task_id: str
    status: ConfirmationStatus
    version: int
    resolved_by: str
    resolved_at: datetime


class ConfirmationGate:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = ConfirmationRepository(session)

    def request(
        self,
        *,
        task_id: str,
        user_id: str,
        action_type: str,
        risk_level: RiskLevel,
        summary: str,
        payload: dict,
        expires_at: datetime,
        missing_fields: list[str] | None = None,
    ) -> ConfirmationRequest:
        task = TaskRepository(self.session).get_for_user(task_id, user_id)
        if task is None:
            raise LookupError(f"task {task_id} was not found")
        confirmation = ConfirmationRequest(
            task_id=task_id,
            action_type=action_type,
            risk_level=risk_level,
            summary=summary,
            payload_json=payload,
            status=ConfirmationStatus.PENDING,
            version=1,
            expires_at=expires_at,
            missing_fields_json=missing_fields or [],
        )
        task.status = TaskStatus.WAITING_CONFIRMATION
        self.session.add(confirmation)
        self.session.flush()
        return confirmation

    def approve(
        self,
        confirmation_id: str,
        *,
        version: int,
        actor_id: str,
        idempotency_key: str,
    ) -> ConfirmationResolution:
        confirmation = self._pending_for_resolution(
            confirmation_id,
            version=version,
            idempotency_key=idempotency_key,
            user_id=actor_id,
        )
        if isinstance(confirmation, ConfirmationResolution):
            return confirmation
        if confirmation.missing_fields_json:
            raise ConfirmationMissingInformation(
                ", ".join(confirmation.missing_fields_json)
            )
        return self._resolve(
            confirmation,
            status=ConfirmationStatus.APPROVED,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
        )

    def reject(
        self,
        confirmation_id: str,
        *,
        version: int,
        actor_id: str,
        idempotency_key: str,
        reason: str,
    ) -> ConfirmationResolution:
        confirmation = self._pending_for_resolution(
            confirmation_id,
            version=version,
            idempotency_key=idempotency_key,
            user_id=actor_id,
        )
        if isinstance(confirmation, ConfirmationResolution):
            return confirmation
        if not reason.strip():
            raise ValueError("rejection reason is required")
        confirmation.rejection_reason = reason.strip()
        return self._resolve(
            confirmation,
            status=ConfirmationStatus.REJECTED,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
        )

    def update_missing_information(
        self,
        confirmation_id: str,
        *,
        version: int,
        values: dict,
        actor_id: str,
    ) -> ConfirmationRequest:
        confirmation = self.repository.get_for_user(
            confirmation_id,
            actor_id,
            for_update=True,
        )
        if confirmation is None:
            raise ConfirmationNotFound(confirmation_id)
        if confirmation.status != ConfirmationStatus.PENDING or confirmation.version != version:
            raise ConfirmationVersionConflict(confirmation_id)
        missing = [key for key in confirmation.missing_fields_json if not values.get(key)]
        confirmation.payload_json = {**confirmation.payload_json, **values}
        confirmation.missing_fields_json = missing
        confirmation.version += 1
        self.session.flush()
        return confirmation

    def complete_missing_information(
        self,
        confirmation_id: str,
        *,
        version: int,
        actor_id: str,
        idempotency_key: str,
    ) -> ConfirmationResolution:
        """Close an information-only gate after its required values were validated."""
        confirmation = self._pending_for_resolution(
            confirmation_id,
            version=version,
            idempotency_key=idempotency_key,
            user_id=actor_id,
        )
        if isinstance(confirmation, ConfirmationResolution):
            return confirmation
        if confirmation.missing_fields_json:
            raise ConfirmationMissingInformation(
                ", ".join(confirmation.missing_fields_json)
            )
        return self._resolve(
            confirmation,
            status=ConfirmationStatus.APPROVED,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
        )

    def _pending_for_resolution(
        self,
        confirmation_id: str,
        *,
        version: int,
        idempotency_key: str,
        user_id: str,
    ) -> ConfirmationRequest | ConfirmationResolution:
        confirmation = self.repository.get_for_user(
            confirmation_id,
            user_id,
            for_update=True,
        )
        if confirmation is None:
            raise ConfirmationNotFound(confirmation_id)
        if (
            confirmation.resolution_idempotency_key == idempotency_key
            and confirmation.resolution_result_json
        ):
            return ConfirmationResolution.model_validate(confirmation.resolution_result_json)
        if confirmation.status != ConfirmationStatus.PENDING or confirmation.version != version:
            raise ConfirmationVersionConflict(confirmation_id)
        expires_at = confirmation.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            confirmation.status = ConfirmationStatus.EXPIRED
            self.session.flush()
            raise ConfirmationExpired(confirmation_id)
        return confirmation

    def _resolve(
        self,
        confirmation: ConfirmationRequest,
        *,
        status: ConfirmationStatus,
        actor_id: str,
        idempotency_key: str,
    ) -> ConfirmationResolution:
        resolved_at = utc_now()
        confirmation.status = status
        confirmation.resolved_by = actor_id
        confirmation.resolved_at = resolved_at
        confirmation.resolution_idempotency_key = idempotency_key
        task = self.session.get(Task, confirmation.task_id)
        if task is not None:
            if status == ConfirmationStatus.APPROVED:
                task.status = TaskStatus.QUEUED
            else:
                task.status = TaskStatus.FAILED
                task.error_json = {"code": "confirmation_rejected"}
        result = ConfirmationResolution(
            id=confirmation.id,
            task_id=confirmation.task_id,
            status=status,
            version=confirmation.version,
            resolved_by=actor_id,
            resolved_at=resolved_at,
        )
        confirmation.resolution_result_json = result.model_dump(mode="json")
        self.session.add(
            AuditLog(
                actor_id=actor_id,
                action=f"confirmation.{status.value}",
                target_type="confirmation",
                target_id=confirmation.id,
                details_json={
                    "task_id": confirmation.task_id,
                    "version": confirmation.version,
                    "action_type": confirmation.action_type,
                },
            )
        )
        self.session.flush()
        return result

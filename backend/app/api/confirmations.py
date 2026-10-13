from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.domain.enums import ConfirmationStatus
from app.domain.models import ConfirmationRequest, Task
from app.repositories.confirmations import ConfirmationRepository
from app.services.confirmation_gate import (
    ConfirmationExpired,
    ConfirmationGate,
    ConfirmationMissingInformation,
    ConfirmationNotFound,
    ConfirmationVersionConflict,
)


router = APIRouter()


class DecisionPayload(BaseModel):
    version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=100)
    reason: str | None = None


class InformationPayload(BaseModel):
    version: int = Field(ge=1)
    values: dict


def serialize_confirmation(item: ConfirmationRequest) -> dict:
    return {
        "id": item.id,
        "task_id": item.task_id,
        "action_type": item.action_type,
        "risk_level": item.risk_level.value,
        "summary": item.summary,
        "payload": item.payload_json,
        "status": item.status.value,
        "version": item.version,
        "missing_fields": item.missing_fields_json,
        "expires_at": item.expires_at,
        "resolved_by": item.resolved_by,
        "resolved_at": item.resolved_at,
        "rejection_reason": item.rejection_reason,
        "created_at": item.created_at,
    }


def raise_api_error(error: Exception) -> None:
    if isinstance(error, ConfirmationNotFound):
        status_code, code, message = 404, "confirmation_not_found", "Confirmation not found"
    elif isinstance(error, ConfirmationVersionConflict):
        status_code, code, message = 409, "confirmation_version_conflict", "Confirmation version is stale"
    elif isinstance(error, ConfirmationExpired):
        status_code, code, message = 410, "confirmation_expired", "Confirmation has expired"
    elif isinstance(error, ConfirmationMissingInformation):
        status_code, code, message = 409, "confirmation_missing_information", str(error)
    else:
        status_code, code, message = 422, "confirmation_invalid", str(error)
    raise HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, "retryable": False, "details": {}},
    ) from error


@router.get("")
def list_confirmations(
    request: Request,
    status: ConfirmationStatus | None = Query(default=None),
):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        statement = (
            select(ConfirmationRequest)
            .join(Task, ConfirmationRequest.task_id == Task.id)
            .where(Task.user_id == user_id)
            .order_by(ConfirmationRequest.created_at.desc())
        )
        if status is not None:
            statement = statement.where(ConfirmationRequest.status == status)
        return [serialize_confirmation(item) for item in session.scalars(statement)]


@router.get("/{confirmation_id}")
def get_confirmation(confirmation_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        item = ConfirmationRepository(session).get_for_user(confirmation_id, user_id)
        if item is None:
            raise_api_error(ConfirmationNotFound(confirmation_id))
        return serialize_confirmation(item)


@router.post("/{confirmation_id}/information")
def update_information(confirmation_id: str, payload: InformationPayload, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            item = ConfirmationGate(session).update_missing_information(
                confirmation_id,
                version=payload.version,
                values=payload.values,
                actor_id=user_id,
            )
            session.commit()
        except Exception as error:
            raise_api_error(error)
        return serialize_confirmation(item)


@router.post("/{confirmation_id}/approve")
def approve_confirmation(confirmation_id: str, payload: DecisionPayload, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            result = ConfirmationGate(session).approve(
                confirmation_id,
                version=payload.version,
                actor_id=user_id,
                idempotency_key=payload.idempotency_key,
            )
            session.commit()
        except Exception as error:
            raise_api_error(error)
        return result.model_dump(mode="json")


@router.post("/{confirmation_id}/reject")
def reject_confirmation(confirmation_id: str, payload: DecisionPayload, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        try:
            result = ConfirmationGate(session).reject(
                confirmation_id,
                version=payload.version,
                actor_id=user_id,
                idempotency_key=payload.idempotency_key,
                reason=payload.reason or "",
            )
            session.commit()
        except Exception as error:
            raise_api_error(error)
        return result.model_dump(mode="json")

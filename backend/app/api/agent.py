from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder

from app.api.conversations import append_user_message, get_conversation_or_404, serialize_message
from app.domain.agent_schemas import AgentMessageRequest, AgentState, AgentTurnResult
from app.domain.enums import MessageRole, TaskStatus
from app.repositories.conversations import ConversationRepository
from app.repositories.tasks import TaskRepository
from app.services import agent_export
from app.services.agent_image_handler import AgentImageHandler
from app.services.agent_orchestrator import AgentOrchestrator
from app.services.confirmation_gate import ConfirmationGate
from app.services.image_service import ImageService
from app.services.session_service import safety_identifier
from app.services.skill_registry import SkillExecutor, create_default_registry
from app.services.workflow_registry import create_default_workflow_registry


router = APIRouter()
ASSET_PLAN_CATEGORIES = ("main_images", "detail_images", "sku_images")
ASSET_SOURCE_STRATEGIES = {"generate", "edit", "layout", "reuse"}


def build_agent_orchestrator(request: Request, session) -> AgentOrchestrator:
    """Construct the controlled orchestrator from request-scoped dependencies only."""
    gateway = request.app.state.model_gateway_factory(session)
    registry = create_default_registry()
    image_handler = AgentImageHandler(session, skill_registry=registry)
    if request.app.state.image_client is not None:
        image_handler = AgentImageHandler(
            session,
            ImageService(request.app.state.image_client, request.app.state.settings, session),
            registry,
        )
    return AgentOrchestrator(
        session,
        gateway,
        SkillExecutor(session, registry, gateway),
        create_default_workflow_registry(registry),
        ConfirmationGate(session),
        image_handler=image_handler,
        safety_identifier_factory=lambda user_id: safety_identifier(
            request.app.state.settings, user_id
        ),
    )


def _turn_state(result: AgentTurnResult | None, task=None) -> AgentState | None:
    if result is not None and result.agent_state is not None:
        return result.agent_state
    if task is None:
        return None
    try:
        return AgentState.model_validate((task.input_json or {}).get("agent_state"))
    except ValueError:
        return None


def _step_projection(step) -> dict:
    return {
        "step_key": step.step_key,
        "skill_name": step.skill_name,
        "status": step.status,
    }


def _current_step(state: AgentState | None) -> dict | None:
    if state is None or state.next_step_index >= len(state.steps):
        return None
    return _step_projection(state.steps[state.next_step_index])


def _state_projection(state: AgentState | None) -> dict | None:
    if state is None:
        return None
    return {
        "workflow_key": state.workflow_key,
        "next_step_index": state.next_step_index,
        "step_count": len(state.steps),
        "missing_fields": list(state.missing_fields),
        "current_step": _current_step(state),
        "steps": [_step_projection(step) for step in state.steps],
        "asset_plan": _asset_plan_projection(state),
    }


def _asset_plan_projection(state: AgentState | None) -> dict | None:
    """Expose only render-safe slots from the durable product asset-plan output."""
    if state is None:
        return None
    source = None
    for step in reversed(state.steps):
        if step.skill_name == "product_asset_plan" and step.status == "completed":
            source = step.output
            break
    if not isinstance(source, dict):
        return None

    asset_plan: dict[str, list[dict[str, str]]] = {}
    for category in ASSET_PLAN_CATEGORIES:
        slots = source.get(category)
        if not isinstance(slots, list):
            return None
        safe_slots: list[dict[str, str]] = []
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            slot_key = slot.get("slot_key")
            purpose = slot.get("purpose")
            source_strategy = slot.get("source_strategy")
            prompt_brief = slot.get("prompt_brief")
            if (
                not all(
                    isinstance(value, str) and value
                    for value in (slot_key, purpose, source_strategy, prompt_brief)
                )
                or source_strategy not in ASSET_SOURCE_STRATEGIES
            ):
                continue
            safe_slots.append(
                {
                    "slot_key": slot_key,
                    "category": category,
                    "purpose": purpose,
                    "source_strategy": source_strategy,
                    "prompt_brief": prompt_brief,
                }
            )
        asset_plan[category] = safe_slots
    return asset_plan


def _assistant_type(result: AgentTurnResult) -> str:
    confirmation = result.confirmation
    if confirmation is not None and confirmation.status.value == "pending":
        return "question" if confirmation.action_type == "provide_information" else "confirmation"
    if result.message and result.message.get("type") == "question":
        return "question"
    if result.task is not None and result.task.status == TaskStatus.COMPLETED:
        return "result"
    if result.task is not None and result.task.status in {
        TaskStatus.NEEDS_ATTENTION,
        TaskStatus.FAILED,
    }:
        return "error"
    if result.message and result.message.get("type") in {
        "status", "question", "result", "confirmation", "error", "handoff"
    }:
        return result.message["type"]
    return "question" if result.needs_clarification else "status"


def _assistant_text(result: AgentTurnResult) -> str:
    if result.message and isinstance(result.message.get("text"), str):
        return result.message["text"]
    return "任务状态已更新。"


def _actions(
    result: AgentTurnResult,
    *,
    task=None,
    confirmation=None,
) -> list[dict[str, Any]]:
    task = task if task is not None else result.task
    confirmation = confirmation if confirmation is not None else result.confirmation
    if confirmation is not None and confirmation.status.value == "pending":
        if confirmation.action_type == "provide_information":
            return [{
                "type": "provide_information",
                "confirmation_id": confirmation.id,
                "missing_fields": list(confirmation.missing_fields_json),
            }]
        return [
            {"type": "approve", "confirmation_id": confirmation.id},
            {"type": "reject", "confirmation_id": confirmation.id},
        ]
    if task is not None and task.status in {
        TaskStatus.QUEUED,
        TaskStatus.NEEDS_ATTENTION,
        TaskStatus.INTERRUPTED,
    }:
        return [{"type": "resume", "task_id": task.id}]
    return []


def _safe_task_error(task) -> dict[str, str] | None:
    """Project persisted failure state without exposing audit/provider details."""
    if not task.error_json:
        return None
    if task.status == TaskStatus.NEEDS_ATTENTION:
        return {
            "code": "agent_needs_attention",
            "message": "任务需要处理后才能继续。",
        }
    if task.status == TaskStatus.INTERRUPTED:
        return {
            "code": "agent_interrupted",
            "message": "任务已中断，可在确认后恢复。",
        }
    if task.status == TaskStatus.FAILED:
        return {
            "code": "agent_task_failed",
            "message": "任务未能完成。",
        }
    return {
        "code": "agent_task_error",
        "message": "任务状态已更新。",
    }


def _agent_confirmation_projection(confirmation) -> dict:
    """Expose only confirmation card data; durable audit payload stays private."""
    return {
        "id": confirmation.id,
        "action_type": confirmation.action_type,
        "risk_level": confirmation.risk_level.value,
        "summary": confirmation.summary,
        "status": confirmation.status.value,
        "version": confirmation.version,
        "missing_fields": list(confirmation.missing_fields_json),
        "expires_at": confirmation.expires_at,
    }


def _serialize_agent_task(task, state: AgentState | None) -> dict:
    """Allow-list task data for Agent clients; audit blobs stay server-side."""
    return {
        "id": task.id,
        "conversation_id": task.conversation_id,
        "title": task.title,
        "status": task.status.value,
        "workflow_key": state.workflow_key if state is not None else None,
        "state": _state_projection(state),
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "error": _safe_task_error(task),
    }


def resolve_taskless_turn_context(
    result: AgentTurnResult,
    *,
    session,
    conversation_id: str,
    user_id: str,
):
    """Attach context only for one pending confirmation scoped to this turn."""
    if result.task is not None:
        return result.task, result.confirmation
    pending = ConfirmationGate(session).repository.list_pending_for_conversation(
        conversation_id,
        user_id,
    )
    if len(pending) != 1:
        return None, None
    confirmation = pending[0]
    task = TaskRepository(session).get_for_user(confirmation.task_id, user_id)
    if task is None or task.conversation_id != conversation_id:
        return None, None
    return task, confirmation


def serialize_agent_turn(
    result: AgentTurnResult,
    *,
    user_message=None,
    assistant_message=None,
    task=None,
    confirmation=None,
) -> dict:
    """Return the fixed Agent HTTP envelope; no internal result fields leak out."""
    task = task if task is not None else result.task
    confirmation = confirmation if confirmation is not None else result.confirmation
    state = _turn_state(result, task)
    serialized_confirmation = (
        _agent_confirmation_projection(confirmation)
        if confirmation is not None
        else None
    )
    return {
        "user": serialize_message(user_message) if user_message is not None else None,
        "assistant": serialize_message(assistant_message) if assistant_message is not None else None,
        "task": _serialize_agent_task(task, state) if task is not None else None,
        "current_step": _current_step(state),
        "confirmation": serialized_confirmation,
        "actions": _actions(result, task=task, confirmation=confirmation),
    }


def persist_assistant_turn(
    repository: ConversationRepository,
    result: AgentTurnResult,
    *,
    conversation_id: str | None = None,
    task=None,
    confirmation=None,
) -> object | None:
    task = task if task is not None else result.task
    confirmation = confirmation if confirmation is not None else result.confirmation
    state = _turn_state(result, task)
    target_conversation_id = conversation_id or (task.conversation_id if task is not None else None)
    if target_conversation_id is None:
        return None
    content: dict[str, Any] = {
        "type": _assistant_type(result),
        "text": _assistant_text(result),
        "task_id": task.id if task is not None else None,
        "task_status": task.status.value if task is not None else None,
        "step": _current_step(state),
        "structured": {
            "workflow_key": state.workflow_key if state is not None else result.workflow_key,
            "executed_steps": list(result.executed_steps),
            "needs_clarification": result.needs_clarification,
            "agent_state": _state_projection(state),
            "asset_plan": _asset_plan_projection(state),
        },
    }
    if confirmation is not None:
        content["confirmation"] = jsonable_encoder(
            _agent_confirmation_projection(confirmation)
        )
    return repository.append_message(target_conversation_id, MessageRole.ASSISTANT, content)


@router.post("/{conversation_id}/agent/messages")
def send_agent_message(
    conversation_id: str,
    payload: AgentMessageRequest,
    request: Request,
):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        conversation = get_conversation_or_404(session, conversation_id, user_id)
        repository = ConversationRepository(session)
        user_message = append_user_message(
            repository,
            conversation,
            content=payload.content,
            model_mode=payload.model_mode,
        )
        # User input is durable before the orchestrator can make any model call.
        session.commit()

        orchestrator = build_agent_orchestrator(request, session)
        pending = orchestrator.confirmation_gate.repository.list_pending_for_conversation(
            conversation_id,
            user_id,
        )
        try:
            result = (
                orchestrator.handle_pending_turn(
                    conversation_id,
                    user_id,
                    payload.content,
                    user_message_id=user_message.id,
                )
                if pending
                else orchestrator.handle_message(
                    conversation_id,
                    user_id,
                    payload.content,
                    payload.model_mode,
                    payload.reasoning_effort,
                )
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail="Conversation not found") from error

        context_task, context_confirmation = resolve_taskless_turn_context(
            result,
            session=session,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        assistant_message = persist_assistant_turn(
            repository,
            result,
            conversation_id=conversation_id,
            task=context_task,
            confirmation=context_confirmation,
        )
        session.commit()
        return serialize_agent_turn(
            result,
            user_message=user_message,
            assistant_message=assistant_message,
            task=context_task,
            confirmation=context_confirmation,
        )


AGENT_RUNNING_STATUSES = {TaskStatus.QUEUED, TaskStatus.RUNNING}


@router.get("/{conversation_id}/agent/status")
def get_agent_work_status(conversation_id: str, request: Request):
    """Report the latest in-progress Agent task so the UI can render a real step bar.

    Agent steps commit their running state before each model call, so a separate
    lightweight request can observe progress while the POST turn is still running.
    """
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        get_conversation_or_404(session, conversation_id, user_id)
        task = TaskRepository(session).find_latest_active_for_conversation(
            user_id,
            conversation_id,
            statuses=AGENT_RUNNING_STATUSES,
        )
        if task is None:
            return {"running": False, "task": None}
        state = _turn_state(None, task)
        return {"running": True, "task": _serialize_agent_task(task, state)}


def _result_message_text(repository, conversation_id: str, task_id: str) -> str:
    """Locate the final result card text persisted for the given Agent task."""
    for message in reversed(repository.list_messages(conversation_id)):
        content = message.content_json or {}
        if (
            isinstance(content, dict)
            and content.get("type") == "result"
            and content.get("task_id") == task_id
        ):
            text = content.get("text")
            if isinstance(text, str):
                return text
    return ""


@router.get("/{conversation_id}/agent/tasks/{task_id}/export")
def export_agent_task_result(
    conversation_id: str,
    task_id: str,
    request: Request,
    format: str = "md",
):
    """Download a finished Agent task result as Markdown / JSON / CSV."""
    fmt = (format or "md").strip().lower()
    if fmt not in agent_export.EXPORT_FORMATS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported export format: {format}",
        )
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        get_conversation_or_404(session, conversation_id, user_id)
        task = TaskRepository(session).get_for_user(task_id, user_id)
        if task is None or task.conversation_id != conversation_id:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status != TaskStatus.COMPLETED:
            raise HTTPException(
                status_code=409,
                detail="Task has not finished yet; nothing to export.",
            )
        summary = _result_message_text(
            ConversationRepository(session),
            conversation_id,
            task_id,
        )
        state = _turn_state(None, task)
        source = None
        if state is not None:
            source = {
                "workflow_key": state.workflow_key,
                "goal": state.goal,
                "steps": [
                    {
                        "step_key": step.step_key,
                        "skill_name": step.skill_name,
                        "status": step.status,
                        "output": step.output,
                    }
                    for step in state.steps
                ],
            }
        content, _extension = agent_export.render_export(
            task,
            summary,
            source=source,
            fmt=fmt,
        )
        filename = agent_export.suggested_filename(task, fmt)
        headers = {
            "content-disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        }
        return Response(
            content=content.encode("utf-8"),
            media_type=agent_export.MEDIA_TYPES[fmt],
            headers=headers,
        )

from __future__ import annotations

from copy import deepcopy
import json

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select

from app.domain.enums import ConfirmationStatus, MessageRole, ModelMode
from app.domain.models import (
    ConfirmationRequest,
    Conversation,
    ImageCall,
    Message,
    ModelCall,
    SkillRun,
    Task,
    TaskRun,
)
from app.domain.schemas import ModelRunRequest, ReasoningEffort
from app.repositories.conversations import ConversationRepository
from app.services.skill_registry import (
    SkillContext,
    SkillExecutor,
    UnknownSkillError,
    create_default_registry,
)
from app.services.session_service import safety_identifier


router = APIRouter()


class ConversationCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    model_mode: ModelMode = ModelMode.MANUAL_GLM


class MessageCreate(BaseModel):
    content: str = Field(min_length=1)
    model_mode: ModelMode
    reasoning_effort: ReasoningEffort = "low"
    skill_name: str | None = None
    skill_payload: dict | None = None


class CompareCreate(BaseModel):
    model_modes: list[ModelMode] = Field(min_length=2, max_length=3)
    reasoning_effort: ReasoningEffort = "low"
    message: str = Field(min_length=1)


def serialize_conversation(conversation: Conversation) -> dict:
    return {
        "id": conversation.id,
        "user_id": conversation.user_id,
        "title": conversation.title,
        "active_model_mode": conversation.active_model_mode.value,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
    }


def serialize_message(message) -> dict:
    return {
        "id": message.id,
        "role": message.role.value,
        "content": message.content_json,
        "model_call_id": message.model_call_id,
        "created_at": message.created_at,
    }


def get_conversation_or_404(session, conversation_id: str, user_id: str) -> Conversation:
    conversation = ConversationRepository(session).get_for_user(conversation_id, user_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def conversation_title_from_message(content: str, max_length: int = 28) -> str:
    normalized = " ".join(content.split())
    return normalized[:max_length] or "新对话"


def should_replace_title(title: str) -> bool:
    return title.strip() in {"新对话", "1688 Agent 试用会话"}


def append_user_message(
    repository: ConversationRepository,
    conversation: Conversation,
    *,
    content: str,
    model_mode: ModelMode,
):
    """Persist an incoming user turn before any model or workflow work begins."""
    if should_replace_title(conversation.title):
        conversation.title = conversation_title_from_message(content)
    conversation.active_model_mode = model_mode
    return repository.append_message(
        conversation.id,
        MessageRole.USER,
        {"text": content},
    )


def context_items(messages) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for message in messages:
        text = message.content_json.get("text")
        if isinstance(text, str):
            items.append({"role": message.role.value, "content": text})
    return items


@router.post("", status_code=status.HTTP_201_CREATED)
def create_conversation(payload: ConversationCreate, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        conversation = ConversationRepository(session).create(
            user_id=user_id,
            title=payload.title,
            model_mode=payload.model_mode,
        )
        session.commit()
        return serialize_conversation(conversation)


@router.get("")
def list_conversations(request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        statement = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        )
        conversations = list(session.scalars(statement))
        conversation_ids = [item.id for item in conversations]
        if not conversation_ids:
            return []

        message_rows = session.execute(
            select(Message.conversation_id, Message.content_json, Message.created_at)
            .where(Message.conversation_id.in_(conversation_ids))
            .order_by(Message.created_at, Message.id)
        ).all()
        message_counts: dict[str, int] = {}
        message_previews: dict[str, str] = {}
        for conversation_id, content, _created_at in message_rows:
            message_counts[conversation_id] = message_counts.get(conversation_id, 0) + 1
            text = content.get("text") if isinstance(content, dict) else None
            if isinstance(text, str) and text.strip():
                message_previews[conversation_id] = " ".join(text.split())[:80]

        task_rows = session.execute(
            select(Task.conversation_id, Task.status, Task.updated_at)
            .where(Task.conversation_id.in_(conversation_ids))
            .order_by(Task.updated_at.desc(), Task.id.desc())
        ).all()
        latest_task_status: dict[str, str] = {}
        for conversation_id, task_status, _updated_at in task_rows:
            if conversation_id and conversation_id not in latest_task_status:
                latest_task_status[conversation_id] = task_status.value

        pending_rows = session.execute(
            select(Task.conversation_id, func.count(ConfirmationRequest.id))
            .join(ConfirmationRequest, ConfirmationRequest.task_id == Task.id)
            .where(
                Task.conversation_id.in_(conversation_ids),
                ConfirmationRequest.status == ConfirmationStatus.PENDING,
            )
            .group_by(Task.conversation_id)
        ).all()
        pending_counts = {conversation_id: count for conversation_id, count in pending_rows}

        result = []
        for conversation in conversations:
            item = serialize_conversation(conversation)
            item.update(
                {
                    "last_message_preview": message_previews.get(conversation.id, "暂无消息"),
                    "message_count": message_counts.get(conversation.id, 0),
                    "pending_confirmation_count": pending_counts.get(conversation.id, 0),
                    "latest_task_status": latest_task_status.get(conversation.id),
                }
            )
            result.append(item)
        return result


@router.get("/{conversation_id}")
def get_conversation(conversation_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        conversation = get_conversation_or_404(session, conversation_id, user_id)
        repository = ConversationRepository(session)
        result = serialize_conversation(conversation)
        result["messages"] = [
            serialize_message(item) for item in repository.list_messages(conversation_id)
        ]
        return result


@router.post("/{conversation_id}/messages")
def send_message(conversation_id: str, payload: MessageCreate, request: Request):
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
        session.commit()

        messages = repository.list_messages(conversation_id)
        gateway = request.app.state.model_gateway_factory(session)
        if payload.skill_name:
            try:
                skill_result = SkillExecutor(
                    session,
                    create_default_registry(),
                    gateway,
                ).execute(
                    payload.skill_name,
                    SkillContext(
                        user_id=user_id,
                        conversation_id=conversation_id,
                        safety_identifier=safety_identifier(request.app.state.settings, user_id),
                        model_mode=payload.model_mode,
                        reasoning_effort=payload.reasoning_effort,
                    ),
                    payload.skill_payload or {"text": payload.content},
                )
            except UnknownSkillError as error:
                raise HTTPException(status_code=404, detail=str(error)) from error
            assistant_message = repository.append_message(
                conversation_id,
                MessageRole.ASSISTANT,
                {
                    "text": json.dumps(skill_result.output, ensure_ascii=False, indent=2),
                    "structured": skill_result.output,
                    "task_id": skill_result.task_id,
                    "skill_run_id": skill_result.skill_run_id,
                    "skill_name": payload.skill_name,
                },
            )
            session.commit()
            return {
                "user": serialize_message(user_message),
                "assistant": serialize_message(assistant_message),
            }

        result = gateway.run(
            ModelRunRequest(
                conversation_id=conversation_id,
                model_mode=payload.model_mode,
                reasoning_effort=payload.reasoning_effort,
                input_items=context_items(messages),
                safety_identifier=safety_identifier(request.app.state.settings, user_id),
            )
        )
        assistant_message = repository.append_message(
            conversation_id,
            MessageRole.ASSISTANT,
            {"text": result.output_text, "model": result.model, "usage": result.usage.model_dump()},
        )
        session.commit()
        return {
            "user": serialize_message(user_message),
            "assistant": serialize_message(assistant_message),
        }


@router.post("/{conversation_id}/compare")
def compare_models(conversation_id: str, payload: CompareCreate, request: Request):
    if len(set(payload.model_modes)) != len(payload.model_modes):
        raise HTTPException(status_code=422, detail="Comparison models must be unique")
    if any(mode == ModelMode.AUTO_PREVIEW for mode in payload.model_modes):
        raise HTTPException(status_code=422, detail="Comparison requires manual models")

    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        conversation = get_conversation_or_404(session, conversation_id, user_id)
        repository = ConversationRepository(session)
        if should_replace_title(conversation.title):
            conversation.title = conversation_title_from_message(payload.message)
        repository.append_message(
            conversation_id,
            MessageRole.USER,
            {"text": payload.message},
        )
        session.commit()
        frozen_context = deepcopy(context_items(repository.list_messages(conversation_id)))
        gateway = request.app.state.model_gateway_factory(session)
        results = []
        for mode in payload.model_modes:
            run_result = gateway.run(
                ModelRunRequest(
                    conversation_id=conversation_id,
                    model_mode=mode,
                    reasoning_effort=payload.reasoning_effort,
                    input_items=deepcopy(frozen_context),
                    safety_identifier=safety_identifier(request.app.state.settings, user_id),
                )
            )
            repository.append_message(
                conversation_id,
                MessageRole.ASSISTANT,
                {
                    "text": run_result.output_text,
                    "model": run_result.model,
                    "comparison": True,
                },
            )
            results.append(
                {
                    "model_mode": mode.value,
                    "model": run_result.model,
                    "output_text": run_result.output_text,
                    "usage": run_result.usage.model_dump(),
                }
            )
        session.commit()
        return {"context_message_count": len(frozen_context), "results": results}


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: str, request: Request):
    """Delete a conversation and every row that depends on it."""
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        conversation = get_conversation_or_404(session, conversation_id, user_id)

        task_ids = select(Task.id).where(Task.conversation_id == conversation_id)
        task_run_ids = select(TaskRun.id).where(TaskRun.task_id.in_(task_ids))
        skill_run_ids = select(SkillRun.id).where(SkillRun.task_run_id.in_(task_run_ids))

        session.execute(delete(Message).where(Message.conversation_id == conversation_id))
        session.execute(
            delete(ConfirmationRequest).where(ConfirmationRequest.task_id.in_(task_ids))
        )
        session.execute(
            delete(ImageCall).where(
                or_(ImageCall.task_id.in_(task_ids), ImageCall.task_run_id.in_(task_run_ids))
            )
        )
        session.execute(
            delete(ModelCall).where(
                or_(
                    ModelCall.task_run_id.in_(task_run_ids),
                    ModelCall.skill_run_id.in_(skill_run_ids),
                )
            )
        )
        session.execute(delete(SkillRun).where(SkillRun.task_run_id.in_(task_run_ids)))
        session.execute(delete(TaskRun).where(TaskRun.task_id.in_(task_ids)))
        session.execute(delete(Task).where(Task.conversation_id == conversation_id))
        session.delete(conversation)
        session.commit()

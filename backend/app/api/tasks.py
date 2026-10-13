from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from app.domain.enums import TaskStatus
from app.domain.models import Task, TaskRun
from app.repositories.conversations import ConversationRepository
from app.repositories.tasks import TaskRepository


router = APIRouter()


def serialize_run(run: TaskRun) -> dict:
    return {
        "id": run.id,
        "attempt": run.attempt,
        "status": run.status.value,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "error": run.error_json,
    }


def serialize_task(task: Task) -> dict:
    return {
        "id": task.id,
        "conversation_id": task.conversation_id,
        "skill_name": task.skill_name,
        "title": task.title,
        "status": task.status.value,
        "input": task.input_json,
        "output": task.output_json,
        "error": task.error_json,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def get_task_or_404(session, task_id: str, user_id: str) -> Task:
    task = TaskRepository(session).get_for_user(task_id, user_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.get("")
def list_tasks(request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        statement = (
            select(Task)
            .where(Task.user_id == user_id)
            .order_by(Task.created_at.desc())
        )
        return [serialize_task(item) for item in session.scalars(statement)]


@router.get("/{task_id}")
def get_task(task_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        task = get_task_or_404(session, task_id, user_id)
        result = serialize_task(task)
        runs = session.scalars(
            select(TaskRun).where(TaskRun.task_id == task_id).order_by(TaskRun.attempt)
        )
        result["runs"] = [serialize_run(run) for run in runs]
        return result


@router.post("/{task_id}/retry")
def retry_task(task_id: str, request: Request):
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        task = get_task_or_404(session, task_id, user_id)
        if task.status not in {TaskStatus.FAILED, TaskStatus.NEEDS_ATTENTION}:
            raise HTTPException(status_code=409, detail="Task is not retryable")
        run = TaskRepository(session).start_run(task_id)
        session.commit()
        return serialize_run(run)


@router.post("/{task_id}/resume")
def resume_task(task_id: str, request: Request):
    """Resume only a user-owned, explicitly resumable Agent task."""
    with request.app.state.session_factory() as session:
        user_id = request.state.user_id
        task = get_task_or_404(session, task_id, user_id)
        if task.status == TaskStatus.WAITING_CONFIRMATION:
            raise HTTPException(status_code=409, detail="Task is waiting for confirmation")
        if task.status not in {
            TaskStatus.QUEUED,
            TaskStatus.NEEDS_ATTENTION,
            TaskStatus.INTERRUPTED,
        }:
            raise HTTPException(status_code=409, detail="Task is not resumable")

        # Keep all workflow/idempotency/possibly-billed decisions in the orchestrator.
        from app.api.agent import (
            build_agent_orchestrator,
            persist_assistant_turn,
            serialize_agent_turn,
        )

        try:
            result = build_agent_orchestrator(request, session).resume(task.id, user_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail="Task not found") from error
        assistant_message = persist_assistant_turn(ConversationRepository(session), result)
        session.commit()
        return serialize_agent_turn(result, assistant_message=assistant_message)

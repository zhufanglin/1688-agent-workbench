from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.agent_schemas import AgentState
from app.domain.enums import ConfirmationStatus, RunStatus, TaskStatus
from app.domain.models import AuditLog, ConfirmationRequest, Task, TaskRun
from app.services.skill_registry import UnknownSkillError, create_default_registry


RECOVERY_ACTOR_ID = "system:recovery"


def _persist_agent_state(task: Task, state: AgentState) -> None:
    input_data = dict(task.input_json or {})
    input_data["agent_state"] = state.model_dump(mode="json")
    task.input_json = input_data


def _recover_agent_task(task: Task) -> tuple[str, dict] | None:
    """Classify one interrupted Agent cursor without performing any work."""
    raw_state = (task.input_json or {}).get("agent_state")
    if raw_state is None:
        route = (task.input_json or {}).get("intent_route")
        if isinstance(route, dict) and route.get("status") in {"running", "possibly_billed"}:
            input_data = dict(task.input_json or {})
            updated_route = dict(route)
            updated_route["status"] = "possibly_billed"
            input_data["intent_route"] = updated_route
            task.input_json = input_data
            task.status = TaskStatus.NEEDS_ATTENTION
            failure = {
                "code": "intent_possibly_billed",
                "message": "Intent extraction may already have completed; automatic replay is disabled.",
            }
            task.error_json = failure
            return "possibly_billed", {
                "decision_type": "possibly_billed",
                "step_key": route.get("step_key"),
                "step_status_before": route.get("status"),
                "step_status_after": "possibly_billed",
            }
        return None

    try:
        state = AgentState.model_validate(raw_state)
    except ValidationError:
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = {
            "code": "invalid_agent_state",
            "message": "Persisted Agent state is invalid after restart.",
        }
        return "invalid_agent_state", {"decision_type": "invalid_agent_state"}

    if state.next_step_index >= len(state.steps):
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = {
            "code": "server_restarted_safe_resume",
            "message": "Completed Agent state requires an explicit resume to finalize the task.",
        }
        return "safe_resume", {
            "decision_type": "safe_resume",
            "completed_step_keys": [step.step_key for step in state.steps],
        }

    step = state.steps[state.next_step_index]
    status_before = step.status
    completed_step_keys = [
        item.step_key for item in state.steps[: state.next_step_index]
        if item.status == "completed"
    ]

    if status_before == "waiting_confirmation":
        task.status = TaskStatus.WAITING_CONFIRMATION
        task.error_json = None
        decision_type = "waiting_confirmation"
    elif status_before in {"running", "possibly_billed"}:
        # A running external-call barrier is ambiguous even for a text Skill.
        # It must never be downgraded to the explicitly retryable state.
        step.status = "possibly_billed"
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = {
            "code": "agent_step_possibly_billed",
            "step_key": step.step_key,
            "message": "The interrupted call may already have been billed; automatic replay is disabled.",
        }
        decision_type = "possibly_billed"
    elif status_before == "interrupted":
        try:
            definition = create_default_registry().get(step.skill_name)
        except UnknownSkillError:
            definition = None
        if definition is not None and definition.handler_type == "text":
            step.status = "failed_retryable"
            task.status = TaskStatus.NEEDS_ATTENTION
            task.error_json = {
                "code": "server_restarted_safe_retry",
                "step_key": step.step_key,
                "message": "The interrupted text step can be retried only after explicit resume.",
            }
            decision_type = "safe_text_retry"
        else:
            step.status = "possibly_billed"
            task.status = TaskStatus.NEEDS_ATTENTION
            task.error_json = {
                "code": "agent_step_possibly_billed",
                "step_key": step.step_key,
                "message": "The interrupted action may already have been billed; automatic replay is disabled.",
            }
            decision_type = "possibly_billed"
    elif status_before in {"queued", "failed_retryable"}:
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = {
            "code": "server_restarted_safe_resume",
            "step_key": step.step_key,
            "message": "The task can continue only after explicit resume.",
        }
        decision_type = "safe_resume"
    else:
        task.status = TaskStatus.NEEDS_ATTENTION
        task.error_json = {
            "code": "server_restarted_needs_attention",
            "step_key": step.step_key,
            "message": "The interrupted task requires manual attention.",
        }
        decision_type = "needs_attention"

    _persist_agent_state(task, state)
    return decision_type, {
        "decision_type": decision_type,
        "step_key": step.step_key,
        "skill_name": step.skill_name,
        "step_status_before": status_before,
        "step_status_after": step.status,
        "completed_step_keys": completed_step_keys,
    }


def _record_recovery_audit(
    session: Session,
    *,
    action: str,
    target_type: str,
    target_id: str,
    details: dict,
) -> None:
    session.add(
        AuditLog(
            actor_id=RECOVERY_ACTOR_ID,
            action=f"recovery.{action}",
            target_type=target_type,
            target_id=target_id,
            details_json=details,
        )
    )


def _mark_expired_confirmation_for_attention(
    session: Session,
    confirmation: ConfirmationRequest,
) -> str | None:
    task = session.get(Task, confirmation.task_id)
    if task is None:
        return None
    task.status = TaskStatus.NEEDS_ATTENTION
    task.error_json = {
        "code": "confirmation_expired",
        "message": "确认已过期，需要人工检查后再决定是否继续。",
    }
    raw_state = (task.input_json or {}).get("agent_state")
    if raw_state is not None:
        try:
            state = AgentState.model_validate(raw_state)
        except ValidationError:
            state = None
        if state is not None and state.next_step_index < len(state.steps):
            step = state.steps[state.next_step_index]
            if step.status == "waiting_confirmation":
                step.status = "needs_attention"
                _persist_agent_state(task, state)
    return task.status.value


def recover_interrupted_work(settings: Settings, session: Session) -> dict:
    interrupted = 0
    expired = 0
    recovery_decisions = 0
    now = datetime.now(timezone.utc)
    for run in session.scalars(select(TaskRun).where(TaskRun.status == RunStatus.RUNNING)):
        task = session.get(Task, run.task_id)
        recovered = _recover_agent_task(task) if task is not None else None
        if recovered is None:
            decision_type = "legacy_interrupted"
            details = {"decision_type": decision_type, "task_run_id": run.id}
            if task is not None:
                task.status = TaskStatus.NEEDS_ATTENTION
                task.error_json = {
                    "code": "server_restarted",
                    "message": "任务因服务重启中断",
                }
        else:
            decision_type, details = recovered
            details = {**details, "task_run_id": run.id}
        run.status = RunStatus.INTERRUPTED
        run.finished_at = now
        run.error_json = dict(task.error_json or {"code": "server_restarted"}) if task else {
            "code": "server_restarted",
            "message": "任务因服务重启中断",
        }
        _record_recovery_audit(
            session,
            action=decision_type,
            target_type="task" if task is not None else "task_run",
            target_id=task.id if task is not None else run.id,
            details=details,
        )
        recovery_decisions += 1
        interrupted += 1
    for confirmation in session.scalars(
        select(ConfirmationRequest).where(
            ConfirmationRequest.status == ConfirmationStatus.PENDING,
            ConfirmationRequest.expires_at < now,
        )
    ):
        confirmation.status = ConfirmationStatus.EXPIRED
        task_status = _mark_expired_confirmation_for_attention(session, confirmation)
        _record_recovery_audit(
            session,
            action="confirmation_expired",
            target_type="confirmation",
            target_id=confirmation.id,
            details={
                "decision_type": "confirmation_expired",
                "task_id": confirmation.task_id,
                "action_type": confirmation.action_type,
                "task_status": task_status,
            },
        )
        recovery_decisions += 1
        expired += 1

    storage_dir = settings.storage_dir.resolve()
    temp_dir = (storage_dir / "tmp").resolve()
    removed_parts = 0
    if temp_dir.is_relative_to(storage_dir) and temp_dir.is_dir():
        cutoff = now - timedelta(hours=24)
        for candidate in temp_dir.glob("*.part"):
            resolved = candidate.resolve()
            if not resolved.is_relative_to(temp_dir) or not resolved.is_file():
                continue
            modified = datetime.fromtimestamp(resolved.stat().st_mtime, tz=timezone.utc)
            if modified < cutoff:
                resolved.unlink(missing_ok=True)
                removed_parts += 1
    session.flush()
    return {
        "interrupted_runs": interrupted,
        "expired_confirmations": expired,
        "removed_parts": removed_parts,
        "recovery_decisions": recovery_decisions,
    }

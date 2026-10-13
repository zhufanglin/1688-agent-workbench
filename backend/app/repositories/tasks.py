from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.enums import RunStatus, TaskStatus
from app.domain.models import Task, TaskRun, utc_now


@dataclass(frozen=True)
class IntentAttemptAdmissionSnapshot:
    open_attempt: Task | None
    next_terminal_ordinal: int


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        user_id: str,
        title: str,
        skill_name: str | None = None,
        input_data: dict | None = None,
        conversation_id: str | None = None,
        task_id: str | None = None,
    ) -> Task:
        values = dict(
            user_id=user_id,
            conversation_id=conversation_id,
            skill_name=skill_name,
            title=title,
            status=TaskStatus.QUEUED,
            input_json=input_data or {},
        )
        if task_id is not None:
            values["id"] = task_id
        task = Task(**values)
        self.session.add(task)
        self.session.flush()
        return task

    def get_for_user(self, task_id: str, user_id: str) -> Task | None:
        statement = select(Task).where(
            Task.id == task_id,
            Task.user_id == user_id,
        )
        return self.session.scalar(statement)

    def find_latest_active_for_conversation(
        self,
        user_id: str,
        conversation_id: str,
        statuses: set[TaskStatus],
    ) -> Task | None:
        """Return the most recent conversation task in one of the given statuses.

        Agent steps commit their running state before each model call, so a
        lightweight progress endpoint can poll this row while the POST turn is
        still being executed on another request/thread.
        """
        statement = (
            select(Task)
            .where(
                Task.user_id == user_id,
                Task.conversation_id == conversation_id,
                Task.status.in_([status.value for status in statuses]),
            )
            .order_by(Task.created_at.desc(), Task.id.desc())
            .limit(1)
        )
        return self.session.scalar(statement)

    def get_run_for_task(self, task_id: str, run_id: str) -> TaskRun:
        statement = select(TaskRun).where(
            TaskRun.id == run_id,
            TaskRun.task_id == task_id,
        )
        run = self.session.scalar(statement)
        if run is None:
            raise LookupError(f"task run {run_id} does not belong to task {task_id}")
        return run

    def get_running_run(self, task_id: str) -> TaskRun | None:
        statement = (
            select(TaskRun)
            .where(TaskRun.task_id == task_id, TaskRun.status == RunStatus.RUNNING)
            .order_by(TaskRun.attempt.desc())
        )
        return self.session.scalar(statement)

    def find_open_intent_attempt(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_fingerprint: str,
    ) -> Task | None:
        """Find an unresolved pre-call intent barrier without adding schema fields."""
        return self.intent_attempt_admission_snapshot(
            user_id=user_id,
            conversation_id=conversation_id,
            request_fingerprint=request_fingerprint,
        ).open_attempt

    def intent_attempt_admission_snapshot(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_fingerprint: str,
    ) -> IntentAttemptAdmissionSnapshot:
        """Capture open-attempt and next-ordinal decisions from one candidate set."""
        statement = (
            select(Task)
            .where(Task.user_id == user_id, Task.conversation_id == conversation_id)
            .order_by(Task.created_at.desc())
        )
        open_attempt = None
        highest_terminal_ordinal = 0
        for task in self.session.scalars(statement):
            route = (task.input_json or {}).get("intent_route")
            if not isinstance(route, dict):
                continue
            if route.get("request_fingerprint") != request_fingerprint:
                continue
            route_status = route.get("status")
            if route_status in {"running", "possibly_billed"}:
                if (
                    open_attempt is None
                    and task.status in {TaskStatus.RUNNING, TaskStatus.NEEDS_ATTENTION}
                ):
                    open_attempt = task
                continue
            ordinal = route.get("attempt_ordinal")
            if isinstance(ordinal, int) and ordinal > highest_terminal_ordinal:
                highest_terminal_ordinal = ordinal
        return IntentAttemptAdmissionSnapshot(
            open_attempt=open_attempt,
            next_terminal_ordinal=highest_terminal_ordinal + 1,
        )

    def next_terminal_intent_attempt_ordinal(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_fingerprint: str,
    ) -> int:
        """Return the next ordinal, ignoring any currently open contender."""
        return self.intent_attempt_admission_snapshot(
            user_id=user_id,
            conversation_id=conversation_id,
            request_fingerprint=request_fingerprint,
        ).next_terminal_ordinal

    def start_run(self, task_id: str) -> TaskRun:
        task = self.session.get(Task, task_id)
        if task is None:
            raise LookupError(f"task {task_id} was not found")
        highest_attempt = self.session.scalar(
            select(func.max(TaskRun.attempt)).where(TaskRun.task_id == task_id)
        )
        run = TaskRun(
            task_id=task_id,
            attempt=(highest_attempt or 0) + 1,
            status=RunStatus.RUNNING,
        )
        task.status = TaskStatus.RUNNING
        self.session.add(run)
        self.session.flush()
        return run

    def update_input(self, task: Task, input_data: dict) -> Task:
        """Replace JSON task input so nested Agent state changes are durable."""
        task.input_json = input_data
        self.session.flush()
        return task

    def finish_run(
        self,
        run_id: str,
        status: RunStatus,
        output: dict | None = None,
        error: dict | None = None,
        *,
        update_task: bool = True,
    ) -> TaskRun:
        run = self.session.get(TaskRun, run_id)
        if run is None:
            raise LookupError(f"task run {run_id} was not found")
        task = self.session.get(Task, run.task_id)
        if task is None:
            raise LookupError(f"task {run.task_id} was not found")

        run.status = status
        run.error_json = error
        if status in {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.INTERRUPTED}:
            run.finished_at = utc_now()

        if not update_task:
            self.session.flush()
            return run

        if status == RunStatus.COMPLETED:
            task.status = TaskStatus.COMPLETED
            task.output_json = output
            task.error_json = None
        elif status == RunStatus.FAILED:
            task.status = TaskStatus.FAILED
            task.error_json = error
        elif status == RunStatus.INTERRUPTED:
            task.status = TaskStatus.NEEDS_ATTENTION
            task.error_json = error

        self.session.flush()
        return run

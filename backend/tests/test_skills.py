from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from app.domain.schemas import ModelRunResult, UsageBreakdown


class FakeSkillGateway:
    def __init__(self, output: dict) -> None:
        self.output = output
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        return ModelRunResult(
            response_id="resp_skill_1",
            model="gpt-5.6-luna" if request.model_mode.value == "manual-glm" else "gpt-5.6-terra",
            output_text=json.dumps(self.output, ensure_ascii=False),
            usage=UsageBreakdown(total_tokens=80),
            latency_ms=30,
            raw_status="completed",
        )


def build_session(tmp_path: Path):
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.models import Base, User

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
    )
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    session = session_factory()
    session.add(User(id="pilot", display_name="试用用户"))
    session.commit()
    return session


def test_default_registry_contains_first_batch_text_skills() -> None:
    try:
        from app.services.skill_registry import create_default_registry
    except ModuleNotFoundError:
        create_default_registry = None
    assert create_default_registry is not None, "skill registry is missing"

    assert create_default_registry().names() == [
        "intent_extract",
        "listing_draft_prepare",
        "product_asset_plan",
        "product_data_prepare",
        "product_image_generate",
        "purchase_list_prepare",
        "store_diagnosis",
        "supplier_compare",
    ]


def test_unknown_skill_never_calls_model(tmp_path: Path) -> None:
    from app.services.skill_registry import (
        SkillContext,
        SkillExecutor,
        UnknownSkillError,
        create_default_registry,
    )

    session = build_session(tmp_path)
    gateway = FakeSkillGateway({})
    executor = SkillExecutor(session, create_default_registry(), gateway)

    with pytest.raises(UnknownSkillError, match="send_money"):
        executor.execute(
            "send_money",
            SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
            {},
        )

    assert gateway.requests == []
    session.close()


def test_intent_extract_validates_output_and_records_skill_run(tmp_path: Path) -> None:
    from app.domain.enums import RiskLevel, RunStatus
    from app.domain.models import SkillRun, Task
    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry

    session = build_session(tmp_path)
    gateway = FakeSkillGateway({
        "scenario": "sourcing",
        "goal": "比较供应商",
        "entities": {"category": "保温杯"},
        "missing_fields": ["目标采购量"],
        "suggested_skill": "supplier_compare",
    })
    result = SkillExecutor(session, create_default_registry(), gateway).execute(
        "intent_extract",
        SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
        {"text": "帮我比较保温杯供应商"},
    )
    saved_skill_run = session.scalar(select(SkillRun))
    saved_task = session.get(Task, result.task_id)

    assert result.status == RunStatus.COMPLETED
    assert result.output["suggested_skill"] == "supplier_compare"
    assert gateway.requests[0].model_mode.value == "manual-glm"
    assert saved_skill_run is not None
    assert saved_skill_run.skill_version == "1.0.0"
    assert saved_skill_run.risk_level == RiskLevel.LOW
    assert saved_task is not None and saved_task.output_json == result.output
    session.close()


def test_execute_in_task_records_multiple_text_skills_without_finishing_parent_run(
    tmp_path: Path,
) -> None:
    """A workflow can append SkillRuns without creating or closing a TaskRun."""
    from app.domain.enums import ModelMode, RiskLevel, RunStatus
    from app.domain.models import SkillRun, Task, TaskRun
    from app.repositories.tasks import TaskRepository
    from app.services.skill_registry import (
        SkillContext,
        SkillDefinition,
        SkillExecutor,
        SkillRegistry,
    )

    class FakeInput(BaseModel):
        text: str

    class FakeOutput(BaseModel):
        text: str

    registry = SkillRegistry()
    for name in ("first_text", "second_text"):
        registry.register(
            SkillDefinition(
                name=name,
                title=name,
                version="1.0.0",
                risk_level=RiskLevel.LOW,
                input_model=FakeInput,
                output_model=FakeOutput,
                default_model_mode=ModelMode.MANUAL_GLM,
                instructions="Return JSON.",
            )
        )
    session = build_session(tmp_path)
    repository = TaskRepository(session)
    task = repository.create(user_id="pilot", title="multi-skill workflow")
    task_run = repository.start_run(task.id)
    gateway = FakeSkillGateway({"text": "processed"})
    executor = SkillExecutor(session, registry, gateway)
    context = SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot")

    first = executor.execute_in_task("first_text", context, {"text": "one"}, task=task, task_run=task_run)
    second = executor.execute_in_task("second_text", context, {"text": "two"}, task=task, task_run=task_run)

    saved_tasks = list(session.scalars(select(Task)))
    saved_skill_runs = list(session.scalars(select(SkillRun).order_by(SkillRun.skill_name)))
    saved_task_run = session.get(TaskRun, task_run.id)
    assert first.task_id == task.id
    assert second.task_id == task.id
    assert len(saved_tasks) == 1
    assert [run.skill_name for run in saved_skill_runs] == ["first_text", "second_text"]
    assert all(run.task_run_id == task_run.id for run in saved_skill_runs)
    assert saved_task_run is not None and saved_task_run.status == RunStatus.RUNNING
    assert saved_task_run.finished_at is None
    session.close()


def test_execute_in_task_flushes_but_does_not_commit_caller_transaction(
    tmp_path: Path,
) -> None:
    """A nested Skill must not make the orchestrator's partial state durable."""
    from app.domain.models import SkillRun
    from app.repositories.tasks import TaskRepository
    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry

    session = build_session(tmp_path)
    repository = TaskRepository(session)
    task = repository.create(user_id="pilot", title="caller-owned transaction")
    task_run = repository.start_run(task.id)
    session.commit()
    gateway = FakeSkillGateway(
        {
            "scenario": "general",
            "goal": "test transaction",
            "entities": {},
            "missing_fields": [],
            "suggested_skill": None,
        }
    )

    SkillExecutor(session, create_default_registry(), gateway).execute_in_task(
        "intent_extract",
        SkillContext(
            user_id="pilot",
            conversation_id=None,
            safety_identifier="safe-pilot",
        ),
        {"text": "test transaction"},
        task=task,
        task_run=task_run,
    )
    session.rollback()

    assert session.scalar(select(SkillRun)) is None
    session.close()


def test_execute_in_task_persists_agent_metadata_but_sends_only_business_input(
    tmp_path: Path,
) -> None:
    """Agent metadata must bind audit evidence without entering the model payload."""
    from app.domain.models import SkillRun
    from app.repositories.tasks import TaskRepository
    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry

    session = build_session(tmp_path)
    repository = TaskRepository(session)
    task = repository.create(user_id="pilot", title="metadata")
    task_run = repository.start_run(task.id)
    gateway = FakeSkillGateway(
        {
            "scenario": "general",
            "goal": "metadata",
            "entities": {},
            "missing_fields": [],
            "suggested_skill": None,
        }
    )
    result = SkillExecutor(session, create_default_registry(), gateway).execute_in_task(
        "intent_extract",
        SkillContext(
            user_id="pilot",
            conversation_id=None,
            safety_identifier="safe-pilot",
        ),
        {"text": "metadata"},
        task=task,
        task_run=task_run,
        agent_execution_metadata={
            "step_key": "intent-extract",
            "idempotency_key": f"{task.id}:intent-extract:v1",
            "skill_version": "1.0.0",
        },
    )

    saved = session.get(SkillRun, result.skill_run_id)
    assert saved.input_json == {
        "text": "metadata",
        "_agent_execution": {
            "step_key": "intent-extract",
            "idempotency_key": f"{task.id}:intent-extract:v1",
            "skill_version": "1.0.0",
        },
    }
    assert json.loads(gateway.requests[0].input_items[1]["content"]) == {
        "text": "metadata",
        "scene": None,
        "history": None,
        "previous_summary": None,
    }
    session.rollback()
    session.close()


def test_execute_in_task_rejects_dedicated_image_handler_before_model_call(
    tmp_path: Path,
) -> None:
    from app.domain.models import SkillRun
    from app.repositories.tasks import TaskRepository
    from app.services.skill_registry import (
        DedicatedSkillHandlerRequired,
        SkillContext,
        SkillExecutor,
        create_default_registry,
    )

    session = build_session(tmp_path)
    repository = TaskRepository(session)
    task = repository.create(user_id="pilot", title="image workflow")
    task_run = repository.start_run(task.id)
    gateway = FakeSkillGateway({})

    with pytest.raises(DedicatedSkillHandlerRequired, match="product_image_generate"):
        SkillExecutor(session, create_default_registry(), gateway).execute_in_task(
            "product_image_generate",
            SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
            {},
            task=task,
            task_run=task_run,
        )

    assert gateway.requests == []
    assert session.scalar(select(SkillRun)) is None
    session.close()


def test_invalid_skill_input_is_rejected_before_task_or_model_call(tmp_path: Path) -> None:
    from pydantic import ValidationError
    from app.domain.models import Task
    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry

    session = build_session(tmp_path)
    gateway = FakeSkillGateway({})
    executor = SkillExecutor(session, create_default_registry(), gateway)

    with pytest.raises(ValidationError, match="at least one product source"):
        executor.execute(
            "product_data_prepare",
            SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
            {},
        )

    assert gateway.requests == []
    assert session.scalar(select(Task)) is None
    session.close()


def test_asset_plan_rejects_wrong_main_image_count(tmp_path: Path) -> None:
    from app.domain.enums import RunStatus
    from app.domain.models import SkillRun, Task
    from app.services.skill_registry import (
        InvalidSkillOutput,
        SkillContext,
        SkillExecutor,
        create_default_registry,
    )

    slot = {
        "slot_key": "main-1",
        "purpose": "白底主图",
        "source_strategy": "edit",
        "prompt_brief": "保留真实商品外观",
    }
    gateway = FakeSkillGateway({
        "main_images": [slot] * 5,
        "detail_images": [{**slot, "slot_key": f"detail-{index}"} for index in range(8)],
        "sku_images": [],
    })
    session = build_session(tmp_path)

    with pytest.raises(InvalidSkillOutput, match="product_asset_plan"):
        SkillExecutor(session, create_default_registry(), gateway).execute(
            "product_asset_plan",
            SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
            {"product": {"name": "保温杯"}},
        )

    skill_run = session.scalar(select(SkillRun))
    task = session.scalar(select(Task))
    assert skill_run is not None and skill_run.status == RunStatus.FAILED
    assert task is not None and task.status.value == "failed"
    assert task.error_json["code"] == "invalid_skill_output"
    assert task.error_json["message"]
    session.close()

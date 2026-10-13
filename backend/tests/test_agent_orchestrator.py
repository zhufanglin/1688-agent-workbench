from __future__ import annotations

import json
from pathlib import Path
from threading import Barrier, Event, Lock, Thread, current_thread
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from sqlalchemy import event, func, select
from sqlalchemy.orm import object_session, sessionmaker

from app.domain.agent_schemas import AgentState, AgentStepState
from app.domain.enums import ModelMode, RiskLevel, RunStatus, TaskStatus
from app.domain.models import ConfirmationRequest, ModelCall, SkillRun, Task, TaskRun, User
from app.domain.schemas import ModelRunResult, UsageBreakdown
from app.repositories.tasks import TaskRepository
from app.services.confirmation_gate import ConfirmationGate
from app.services.skill_registry import (
    AGENT_EXECUTION_METADATA_KEY,
    SkillContext,
    SkillDefinition,
    SkillExecutor,
    SkillRegistry,
    SkillRunResult,
    create_default_registry,
)
from app.services.workflow_registry import (
    WorkflowDefinition,
    WorkflowStepDefinition,
    WorkflowTemplateRegistry,
    create_default_workflow_registry,
)


class FakeGateway:
    def __init__(self, *outputs: dict | str) -> None:
        self.outputs = list(outputs)
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        output = self.outputs.pop(0)
        return ModelRunResult(
            response_id=f"resp_{len(self.requests)}",
            model="gpt-5.6-luna",
            output_text=(
                output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
            ),
            usage=UsageBreakdown(total_tokens=10),
            latency_ms=1,
            raw_status="completed",
        )


class FakeInput(BaseModel):
    text: str | None = None


class FakeOutput(BaseModel):
    value: str


class FakeExecutor:
    def __init__(
        self,
        registry: SkillRegistry,
        outputs: dict[str, dict] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.registry = registry
        self.outputs = outputs or {}
        self.errors = errors or {}
        self.calls: list[tuple[str, str, str]] = []

    def execute_in_task(
        self,
        skill_name: str,
        context: SkillContext,
        payload: dict,
        *,
        task,
        task_run,
        agent_execution_metadata=None,
    ) -> SkillRunResult:
        self.calls.append((skill_name, task.id, task_run.id))
        if skill_name in self.errors:
            raise self.errors[skill_name]
        output = self.outputs.get(skill_name, {"value": skill_name})
        session = object_session(task)
        assert session is not None
        persisted_input = dict(payload)
        if agent_execution_metadata is not None:
            persisted_input[AGENT_EXECUTION_METADATA_KEY] = dict(agent_execution_metadata)
        skill_run = SkillRun(
            task_run_id=task_run.id,
            skill_name=skill_name,
            skill_version=self.registry.get(skill_name).version,
            risk_level=self.registry.get(skill_name).risk_level,
            input_json=persisted_input,
            output_json=output,
            status=RunStatus.COMPLETED,
        )
        session.add(skill_run)
        session.flush()
        return SkillRunResult(
            skill_run_id=skill_run.id,
            task_id=task.id,
            status="completed",
            output=output,
        )


def build_session(tmp_path: Path):
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.models import Base, Conversation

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
    session.add_all(
        [
            User(id="pilot", display_name="试用用户"),
            User(id="other", display_name="其他用户"),
        ]
    )
    conversation = Conversation(
        user_id="pilot",
        title="Agent 测试",
        active_model_mode=ModelMode.MANUAL_GLM,
    )
    session.add(conversation)
    session.commit()
    return session, conversation


def custom_registries(*skill_names: str, handler_type: str = "text"):
    skill_registry = SkillRegistry()
    for name in skill_names:
        skill_registry.register(
            SkillDefinition(
                name=name,
                title=name,
                version="1.0.0",
                risk_level=RiskLevel.MEDIUM if handler_type == "image" else RiskLevel.LOW,
                input_model=FakeInput,
                output_model=FakeOutput,
                default_model_mode=ModelMode.MANUAL_GLM,
                instructions="Return JSON.",
                handler_type=handler_type,
            )
        )
    workflow = WorkflowDefinition(
        "custom_workflow",
        tuple(
            WorkflowStepDefinition(f"step-{index}", name)
            for index, name in enumerate(skill_names)
        ),
    )
    return skill_registry, WorkflowTemplateRegistry((workflow,), skill_registry)


def product_data_only_workflows(skills: SkillRegistry) -> WorkflowTemplateRegistry:
    defaults = create_default_workflow_registry(skills)
    return WorkflowTemplateRegistry((defaults.get("product_data_workflow"),), skills)


def build_orchestrator(session, gateway, executor, workflows):
    from app.services.agent_orchestrator import AgentOrchestrator

    return AgentOrchestrator(
        session,
        gateway,
        executor,
        workflows,
        ConfirmationGate(session),
        safety_identifier_factory=lambda user_id: f"safe-{user_id}",
    )


def intent(*, suggested_skill: str | None, missing_fields: list[str] | None = None) -> dict:
    return {
        "scenario": "manufacturing",
        "goal": "整理保温杯商品资料",
        "entities": {"category": "保温杯"},
        "missing_fields": missing_fields or [],
        "suggested_skill": suggested_skill,
    }


def test_recognized_request_creates_one_task_and_completes_allowlisted_text_steps(
    tmp_path: Path,
) -> None:
    """A missing workflow route or duplicate task/step execution must fail this test."""
    session, conversation = build_session(tmp_path)
    gateway = FakeGateway(
        intent(suggested_skill="product_data_prepare"),
        {
            "product": {"name": "保温杯"},
            "attributes": {"material": "不锈钢"},
            "evidence": ["用户输入"],
            "missing_fields": [],
        },
    )
    skills = create_default_registry()
    orchestrator = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        product_data_only_workflows(skills),
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "整理这款保温杯的商品资料",
        ModelMode.MANUAL_GLM,
        "medium",
    )

    assert result.task.status == TaskStatus.COMPLETED
    assert result.workflow_key == "product_data_workflow"
    assert result.executed_steps == ["intent-extract", "prepare-product-data"]
    assert result.executed_steps.count("prepare-product-data") == 1
    assert session.scalar(select(func.count()).select_from(Task)) == 1
    saved = AgentState.model_validate(result.task.input_json["agent_state"])
    assert saved.next_step_index == 2
    assert [step.status for step in saved.steps] == ["completed", "completed"]
    assert [step.idempotency_key for step in saved.steps] == [
        f"{result.task.id}:intent-extract:v1",
        f"{result.task.id}:prepare-product-data:v1",
    ]
    assert gateway.requests[0].model_mode == ModelMode.MANUAL_GLM
    skill_runs = list(session.scalars(select(SkillRun).order_by(SkillRun.id)))
    assert {run.skill_name for run in skill_runs} == {
        "intent_extract",
        "product_data_prepare",
    }
    intent_run = next(run for run in skill_runs if run.skill_name == "intent_extract")
    assert gateway.requests[0].task_run_id == intent_run.task_run_id
    assert gateway.requests[0].skill_run_id == intent_run.id
    session.close()


def _product_result(
    *,
    product: dict,
    attributes: dict | None = None,
    missing: list[str] | None = None,
) -> dict:
    return {
        "product": product,
        "attributes": attributes or {},
        "evidence": ["商品原始资料"],
        "missing_fields": missing or [],
    }


def test_product_residual_facts_are_asked_and_converge_after_partial_fills(tmp_path: Path) -> None:
    """整理商品资料后若仍有缺项，应逐轮列出并让用户部分补充后再收敛。

    用户每条消息只补一部分时不得报“无法识别”，未补项必须继续出现在新的
    待补确认里，直到缺项为空（最终 product_data_prepare 只会被重跑补齐轮数）。
    """
    session, conversation = build_session(tmp_path)
    gateway = FakeGateway(
        intent(suggested_skill="product_data_prepare"),
        _product_result(
            product={"name": "保温杯"},
            attributes={"material": "316L 不锈钢"},
            missing=["品牌", "容量"],
        ),
        _product_result(
            product={"name": "保温杯", "brand": "北纬"},
            attributes={"material": "316L 不锈钢", "brand": "北纬"},
            missing=["容量"],
        ),
        _product_result(
            product={"name": "保温杯", "brand": "北纬", "capacity": "500ml"},
            attributes={"material": "316L 不锈钢", "brand": "北纬", "capacity": "500ml"},
        ),
    )
    skills = create_default_registry()
    orchestrator = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        product_data_only_workflows(skills),
    )

    first = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "整理这款保温杯的商品资料",
        ModelMode.MANUAL_GLM,
        "medium",
    )
    assert first.task.status == TaskStatus.WAITING_CONFIRMATION
    assert first.needs_clarification is True
    assert first.executed_steps == ["intent-extract", "prepare-product-data"]
    assert first.confirmation.action_type == "provide_information"
    assert first.confirmation.missing_fields_json == ["品牌", "容量"]
    assert "品牌" in first.message["text"] and "容量" in first.message["text"]
    saved = AgentState.model_validate(first.task.input_json["agent_state"])
    assert saved.next_step_index == 1
    assert saved.steps[1].status == "waiting_confirmation"
    assert saved.missing_fields == ["品牌", "容量"]

    second = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "品牌是北纬",
        user_message_id="round-brand",
    )
    assert second.task.status == TaskStatus.WAITING_CONFIRMATION
    assert second.confirmation.missing_fields_json == ["容量"]
    assert "容量" in second.message["text"]
    second_state = AgentState.model_validate(second.task.input_json["agent_state"])
    assert second_state.steps[1].status == "waiting_confirmation"
    assert second_state.entities.get("text", "").endswith("品牌是北纬")
    product_runs = [
        run
        for run in session.scalars(select(SkillRun).order_by(SkillRun.id))
        if run.skill_name == "product_data_prepare"
    ]
    assert len(product_runs) == 2

    third = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "容量是 500ml",
        user_message_id="round-capacity",
    )
    assert third.task.status == TaskStatus.COMPLETED
    final_state = AgentState.model_validate(third.task.input_json["agent_state"])
    assert final_state.next_step_index == 2
    assert [step.status for step in final_state.steps] == ["completed", "completed"]
    assert final_state.entities.get("text", "").endswith("容量是 500ml")
    assert final_state.steps[1].output.get("missing_fields") == []
    product_runs = [
        run
        for run in session.scalars(select(SkillRun).order_by(SkillRun.id))
        if run.skill_name == "product_data_prepare"
    ]
    assert len(product_runs) == 3
    # intent + 三次商品重跑 + 收尾时尝试的总结调用（无输出被容错）
    assert len(gateway.requests) == 5
    session.close()


def test_product_facts_skip_finishes_and_reports_unconfirmed_fields(tmp_path: Path) -> None:
    """用户明确“跳过这些缺失项”时，商品整理应直接收尾并说明未能确认的项，不再重跑。"""
    session, conversation = build_session(tmp_path)
    gateway = FakeGateway(
        intent(suggested_skill="product_data_prepare"),
        _product_result(
            product={"name": "保温杯"},
            attributes={"material": "316L 不锈钢"},
            missing=["品牌"],
        ),
    )
    skills = create_default_registry()
    orchestrator = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        product_data_only_workflows(skills),
    )

    waiting = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "整理这款保温杯的商品资料",
        ModelMode.MANUAL_GLM,
        "medium",
    )
    assert waiting.task.status == TaskStatus.WAITING_CONFIRMATION
    assert waiting.confirmation.missing_fields_json == ["品牌"]

    finished = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "品牌信息我确实没有，跳过这些缺失项",
        user_message_id="round-skip",
    )
    assert finished.task.status == TaskStatus.COMPLETED
    assert "品牌" in finished.message["text"]
    final_state = AgentState.model_validate(finished.task.input_json["agent_state"])
    assert final_state.next_step_index == 2
    assert [step.status for step in final_state.steps] == ["completed", "completed"]
    assert final_state.missing_fields == []
    # 跳过不应触发额外的商品重跑
    assert len(gateway.requests) == 2
    session.close()


def test_unknown_or_ambiguous_suggestion_executes_no_skill_and_asks_for_clarification(
    tmp_path: Path,
) -> None:
    """Treating model-generated Skill names as executable must fail this test."""
    session, conversation = build_session(tmp_path)
    gateway = FakeGateway(intent(suggested_skill="made_up_skill"))
    skills = create_default_registry()
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        gateway,
        executor,
        product_data_only_workflows(skills),
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "做一个系统里没有的动作",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.needs_clarification is True
    assert result.task is not None
    assert result.executed_steps == []
    assert executor.calls == []
    assert session.scalar(select(func.count()).select_from(Task)) == 1
    assert session.scalar(select(func.count()).select_from(SkillRun)) == 1
    session.close()


def test_missing_intent_information_persists_state_and_stops_at_confirmation(
    tmp_path: Path,
) -> None:
    """Executing a business step while required information is missing must fail this test.

    Free-form semantic labels from the intent output are normalized to the real
    Skill input-field name (``text``) so the follow-up reply can be validated.
    """
    session, conversation = build_session(tmp_path)
    gateway = FakeGateway(
        intent(suggested_skill="product_data_prepare", missing_fields=["产品原始资料"])
    )
    skills = create_default_registry()
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        gateway,
        executor,
        product_data_only_workflows(skills),
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "帮我整理商品",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.task.status == TaskStatus.WAITING_CONFIRMATION
    assert result.needs_clarification is True
    assert result.executed_steps == ["intent-extract"]
    assert result.confirmation.action_type == "provide_information"
    assert result.confirmation.missing_fields_json == ["text"]
    assert executor.calls == []
    assert AgentState.model_validate(result.task.input_json["agent_state"]).next_step_index == 1

    resumed = orchestrator.resume(result.task.id, "pilot")

    assert resumed.task.status == TaskStatus.WAITING_CONFIRMATION
    assert resumed.agent_state.steps[1].status == "waiting_confirmation"
    assert executor.calls == []
    session.close()


def test_turn_executes_at_most_five_steps_then_resume_finishes_remaining_step(
    tmp_path: Path,
) -> None:
    """An unbounded loop or failure to persist the continuation index must fail this test."""
    session, conversation = build_session(tmp_path)
    names = ("intent_extract", *(f"safe_{index}" for index in range(5)))
    skills, workflows = custom_registries(*names)
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill="safe_0")),
        executor,
        workflows,
    )

    first = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "执行六个安全步骤",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert first.task.status == TaskStatus.QUEUED
    assert first.executed_steps == [f"step-{index}" for index in range(5)]
    assert first.agent_state.next_step_index == 5

    resumed = orchestrator.resume(first.task.id, "pilot")

    assert resumed.task.status == TaskStatus.COMPLETED
    assert resumed.executed_steps == ["step-5"]
    assert [call[0] for call in executor.calls] == list(names[1:])
    session.close()


def test_new_message_intent_always_consumes_one_step_of_the_five_step_budget(
    tmp_path: Path,
) -> None:
    """A workflow without intent_extract must still have only four business calls this turn."""
    session, conversation = build_session(tmp_path)
    names = tuple(f"business_{index}" for index in range(5))
    skills, workflows = custom_registries(*names)
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill=names[0])),
        executor,
        workflows,
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "意图识别后执行五个业务步骤",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.task.status == TaskStatus.QUEUED
    assert result.executed_steps == [f"step-{index}" for index in range(4)]
    assert result.agent_state.next_step_index == 4
    assert [call[0] for call in executor.calls] == list(names[:4])
    session.close()


def test_invalid_intent_output_returns_diagnostic_clarification_without_task(
    tmp_path: Path,
) -> None:
    """Malformed model output must not escape the controlled intent boundary."""
    session, conversation = build_session(tmp_path)
    skills = create_default_registry()
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        FakeGateway("not-json"),
        executor,
        create_default_workflow_registry(skills),
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "无法解析的意图",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.needs_clarification is True
    assert result.task is not None
    assert result.message["diagnostic"]["code"] == "invalid_intent_output"
    assert executor.calls == []
    assert session.scalar(select(func.count()).select_from(Task)) == 1
    assert session.scalar(select(func.count()).select_from(SkillRun)) == 1
    session.close()


def test_intent_post_call_crash_keeps_barrier_and_duplicate_message_never_replays(
    tmp_path: Path,
) -> None:
    """A crash after Mini returns must leave an open fingerprint that blocks a second call."""
    session, conversation = build_session(tmp_path)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    gateway = FakeGateway(
        intent(suggested_skill="product_data_prepare"),
        intent(suggested_skill="product_data_prepare"),
    )
    skills = create_default_registry()
    workflows = product_data_only_workflows(skills)
    orchestrator = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        workflows,
    )
    injected = {"raised": False}

    def fail_first_post_intent_commit(current_session) -> None:
        if len(gateway.requests) == 1 and not injected["raised"]:
            injected["raised"] = True
            raise RuntimeError("simulated crash after intent result")

    event.listen(session, "before_commit", fail_first_post_intent_commit)
    with pytest.raises(RuntimeError, match="after intent result"):
        orchestrator.handle_message(
            conversation.id,
            "pilot",
            "整理商品资料",
            ModelMode.MANUAL_GLM,
            "low",
        )
    session.close()

    with factory() as recovered:
        provisional = recovered.scalar(select(Task))
        assert provisional is not None
        route = provisional.input_json["intent_route"]
        assert route["status"] == "running"
        assert len(route["request_fingerprint"]) == 64
        result = build_orchestrator(
            recovered,
            gateway,
            SkillExecutor(recovered, skills, gateway),
            workflows,
        ).handle_message(
            conversation.id,
            "pilot",
            "整理商品资料",
            ModelMode.MANUAL_GLM,
            "low",
        )

        assert len(gateway.requests) == 1
        assert result.task.id == provisional.id
        assert result.task.status == TaskStatus.NEEDS_ATTENTION
        assert result.task.input_json["intent_route"]["status"] == "possibly_billed"
        run = recovered.scalar(select(TaskRun).where(TaskRun.task_id == provisional.id))
        assert run is not None and run.status == RunStatus.INTERRUPTED


def test_resume_of_open_intent_barrier_marks_possibly_billed_without_model_call(
    tmp_path: Path,
) -> None:
    """Direct recovery of a provisional intent Task must never replay Mini."""
    session, conversation = build_session(tmp_path)
    repository = TaskRepository(session)
    task = repository.create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="provisional intent",
        skill_name="__intent_route__",
        input_data={
            "intent_route": {
                "status": "running",
                "request_fingerprint": "f" * 64,
                "step_key": "intent-route",
                "idempotency_key": "intent-key",
                "skill_version": "1.0.0",
                "input": {"text": "resume", "scene": None},
            }
        },
    )
    task_run = repository.start_run(task.id)
    session.commit()
    gateway = FakeGateway(intent(suggested_skill="product_data_prepare"))
    skills = create_default_registry()

    result = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        product_data_only_workflows(skills),
    ).resume(task.id, "pilot")

    assert gateway.requests == []
    assert result.task.status == TaskStatus.NEEDS_ATTENTION
    assert result.task.input_json["intent_route"]["status"] == "possibly_billed"
    assert session.get(TaskRun, task_run.id).status == RunStatus.INTERRUPTED
    session.close()


def test_concurrent_identical_messages_share_one_provisional_task_and_model_call(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Two sessions crossing the lookup/create gap must not both call Mini."""
    from app.config import Settings
    from app.repositories.usage import UsageRepository
    from app.services.model_gateway import ModelGateway
    from app.services.usage_recorder import UsageRecorder

    session, conversation = build_session(tmp_path)
    database_url = str(session.get_bind().url)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    conversation_id = conversation.id
    session.close()
    settings = Settings(
        database_url=database_url,
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
    )

    lookup_barrier = Barrier(2)
    original_snapshot = TaskRepository.intent_attempt_admission_snapshot

    def synchronized_snapshot(repository, **kwargs):
        snapshot = original_snapshot(repository, **kwargs)
        if snapshot.open_attempt is None:
            lookup_barrier.wait(timeout=10)
        return snapshot

    monkeypatch.setattr(
        TaskRepository, "intent_attempt_admission_snapshot", synchronized_snapshot
    )

    class Responses:
        """GLM 走方舟 chat 协议：入参 `messages`，返回 `choices[0].message`。"""

        def __init__(self) -> None:
            self.lock = Lock()
            self.calls = 0

        def create(self, **kwargs):
            with self.lock:
                self.calls += 1
                response_id = f"intent_{self.calls}"
            return SimpleNamespace(
                id=response_id,
                choices=[SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps(intent(suggested_skill="made_up_skill"))),
                    finish_reason="stop",
                )],
                usage=SimpleNamespace(
                    prompt_tokens=1,
                    completion_tokens=1,
                    total_tokens=2,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=0),
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
                ),
            )

    responses = Responses()
    client = SimpleNamespace(chat=SimpleNamespace(completions=responses))
    results = []
    errors = []
    result_lock = Lock()

    def invoke() -> None:
        try:
            with factory() as worker_session:
                gateway = ModelGateway(
                    client=client,
                    settings=settings,
                    usage_recorder=UsageRecorder(UsageRepository(worker_session)),
                    sleep=lambda _: None,
                )
                skills = create_default_registry()
                result = build_orchestrator(
                    worker_session,
                    gateway,
                    SkillExecutor(worker_session, skills, gateway),
                    product_data_only_workflows(skills),
                ).handle_message(
                    conversation_id,
                    "pilot",
                    "same concurrent request",
                    ModelMode.MANUAL_GLM,
                    "low",
                )
            with result_lock:
                results.append(result)
        except Exception as error:  # pragma: no cover - asserted below
            with result_lock:
                errors.append(error)

    workers = [Thread(target=invoke), Thread(target=invoke)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)

    assert all(not worker.is_alive() for worker in workers)
    assert errors == []
    assert len(results) == 2
    assert any(
        result.task.status == TaskStatus.NEEDS_ATTENTION
        and result.task.input_json["intent_route"]["status"] == "possibly_billed"
        for result in results
    )
    with factory() as verification:
        assert verification.scalar(select(func.count()).select_from(Task)) == 1
        assert verification.scalar(select(func.count()).select_from(ModelCall)) == 1
    # 两次 provider 调用 = 1 次意图解析 + 未命中后的 1 次自由对话兜底；
    # 兜底请求不带任务上下文，不产生额外 ModelCall（计费屏障仍为 1 次）
    assert responses.calls == 2


def test_delayed_ordinal_request_reuses_first_attempt_after_winner_finishes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """A contender admitted before the winner finishes must retain ordinal one."""
    from app.config import Settings
    from app.repositories.usage import UsageRepository
    from app.services.model_gateway import ModelGateway
    from app.services.usage_recorder import UsageRecorder

    session, conversation = build_session(tmp_path)
    database_url = str(session.get_bind().url)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    conversation_id = conversation.id
    session.close()
    settings = Settings(
        database_url=database_url,
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
    )

    admission_barrier = Barrier(2)
    fast_request_finished = Event()
    original_snapshot = TaskRepository.intent_attempt_admission_snapshot

    def delay_after_initial_snapshot(repository, **kwargs):
        snapshot = original_snapshot(repository, **kwargs)
        admission_barrier.wait(timeout=10)
        if current_thread().name == "delayed-ordinal":
            assert fast_request_finished.wait(timeout=10)
        return snapshot

    monkeypatch.setattr(
        TaskRepository,
        "intent_attempt_admission_snapshot",
        delay_after_initial_snapshot,
    )

    class Responses:
        """GLM 走方舟 chat 协议：入参 `messages`，返回 `choices[0].message`。"""

        def __init__(self) -> None:
            self.lock = Lock()
            self.calls = 0

        def create(self, **kwargs):
            with self.lock:
                self.calls += 1
                response_id = f"intent_{self.calls}"
            return SimpleNamespace(
                id=response_id,
                choices=[SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps(intent(suggested_skill="made_up_skill"))),
                    finish_reason="stop",
                )],
                usage=SimpleNamespace(
                    prompt_tokens=1,
                    completion_tokens=1,
                    total_tokens=2,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=0),
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
                ),
            )

    responses = Responses()
    client = SimpleNamespace(chat=SimpleNamespace(completions=responses))
    results = []
    errors = []
    result_lock = Lock()

    def invoke() -> None:
        try:
            with factory() as worker_session:
                gateway = ModelGateway(
                    client=client,
                    settings=settings,
                    usage_recorder=UsageRecorder(UsageRepository(worker_session)),
                    sleep=lambda _: None,
                )
                skills = create_default_registry()
                result = build_orchestrator(
                    worker_session,
                    gateway,
                    SkillExecutor(worker_session, skills, gateway),
                    product_data_only_workflows(skills),
                ).handle_message(
                    conversation_id,
                    "pilot",
                    "same request with delayed ordinal",
                    ModelMode.MANUAL_GLM,
                    "low",
                )
            with result_lock:
                results.append(result)
        except Exception as error:  # pragma: no cover - asserted below
            with result_lock:
                errors.append(error)
        finally:
            if current_thread().name == "fast-request":
                fast_request_finished.set()

    workers = [
        Thread(target=invoke, name="delayed-ordinal"),
        Thread(target=invoke, name="fast-request"),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)

    assert all(not worker.is_alive() for worker in workers)
    assert errors == []
    assert len(results) == 2
    with factory() as verification:
        tasks = list(verification.scalars(select(Task)))
        model_call_count = verification.scalar(
            select(func.count()).select_from(ModelCall)
        )
        # 意图解析 1 次 ModelCall；provider 调用含未命中后的自由对话兜底共 2 次
        assert (len(tasks), model_call_count, responses.calls) == (1, 1, 2)
        assert tasks[0].input_json["intent_route"]["attempt_ordinal"] == 1
    assert any(
        result.task.status == TaskStatus.NEEDS_ATTENTION
        and result.task.input_json["intent_route"]["status"] == "possibly_billed"
        for result in results
    )


def test_terminal_intent_attempt_allows_same_text_with_next_ordinal(tmp_path: Path) -> None:
    """A finished audit Task must not permanently deduplicate later user intent."""
    session, conversation = build_session(tmp_path)
    # 每次处理 = 意图解析 + 未命中后的自由对话兜底
    gateway = FakeGateway(
        intent(suggested_skill="made_up_skill"),
        "抱歉没听清，你可以说清楚想整理什么商品资料或比较哪些供应商。",
        intent(suggested_skill="made_up_skill"),
        "抱歉没听清，你可以说清楚想整理什么商品资料或比较哪些供应商。",
    )
    skills = create_default_registry()
    orchestrator = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        product_data_only_workflows(skills),
    )

    first = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "same request after terminal result",
        ModelMode.MANUAL_GLM,
        "low",
    )
    second = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "same request after terminal result",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert first.task.id != second.task.id
    assert first.task.input_json["intent_route"]["attempt_ordinal"] == 1
    assert second.task.input_json["intent_route"]["attempt_ordinal"] == 2
    # 每次处理 = 意图解析 + 未命中后的自由对话兜底（FakeGateway 无第二个输出，按设计降级）
    assert len(gateway.requests) == 4
    session.close()


def test_resume_skips_completed_steps_and_retries_failed_retryable_only_for_owner(
    tmp_path: Path,
) -> None:
    """Replaying completed work or bypassing Task ownership must fail this test."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0", "safe_1")
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(session, FakeGateway(), executor, workflows)
    repository = TaskRepository(session)
    task = repository.create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="可恢复任务",
        skill_name="custom_workflow",
    )
    state = AgentState(
        goal="恢复工作",
        scenario="general",
        entities={},
        missing_fields=[],
        workflow_key="custom_workflow",
        steps=[
            AgentStepState(
                step_key="step-0",
                skill_name="safe_0",
                status="completed",
                input={"text": "恢复工作"},
                output={"value": "done"},
                idempotency_key=f"{task.id}:step-0:v1",
            ),
            AgentStepState(
                step_key="step-1",
                skill_name="safe_1",
                status="failed_retryable",
                input={"text": "恢复工作"},
                output={},
                idempotency_key=f"{task.id}:step-1:v1",
            ),
        ],
        next_step_index=1,
    )
    task.input_json = {
        "agent_state": state.model_dump(mode="json"),
        "execution": {"model_mode": "manual-glm", "reasoning_effort": "low"},
    }
    first_run = repository.start_run(task.id)
    session.add(
        SkillRun(
            task_run_id=first_run.id,
            skill_name="safe_0",
            skill_version="1.0.0",
            risk_level=RiskLevel.LOW,
            input_json={
                "text": "恢复工作",
                AGENT_EXECUTION_METADATA_KEY: {
                    "step_key": "step-0",
                    "idempotency_key": f"{task.id}:step-0:v1",
                    "skill_version": "1.0.0",
                },
            },
            output_json={"value": "done"},
            status=RunStatus.COMPLETED,
        )
    )
    repository.finish_run(first_run.id, RunStatus.FAILED, update_task=False)
    task.status = TaskStatus.NEEDS_ATTENTION
    session.commit()

    with pytest.raises(LookupError):
        orchestrator.resume(task.id, "other")
    assert executor.calls == []

    result = orchestrator.resume(task.id, "pilot")

    assert result.executed_steps == ["step-1"]
    assert [call[0] for call in executor.calls] == ["safe_1"]
    assert result.agent_state.next_step_index == 2
    assert result.task.status == TaskStatus.COMPLETED
    session.close()


def test_resume_refuses_to_replay_possibly_billed_step(tmp_path: Path) -> None:
    """Any replay of an uncertain paid step must fail this test."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0")
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(session, FakeGateway(), executor, workflows)
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="扣费状态未知",
        skill_name="custom_workflow",
    )
    state = AgentState(
        goal="恢复工作",
        scenario="general",
        entities={},
        missing_fields=[],
        workflow_key="custom_workflow",
        steps=[
            AgentStepState(
                step_key="step-0",
                skill_name="safe_0",
                status="possibly_billed",
                input={"text": "恢复工作"},
                output={},
                idempotency_key=f"{task.id}:step-0:v1",
            )
        ],
        next_step_index=0,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    task.status = TaskStatus.NEEDS_ATTENTION
    session.commit()

    result = orchestrator.resume(task.id, "pilot")

    assert result.task.status == TaskStatus.NEEDS_ATTENTION
    assert result.executed_steps == []
    assert executor.calls == []
    assert result.agent_state.steps[0].status == "possibly_billed"
    session.close()


def test_image_handler_stops_at_confirmation_without_executing_paid_work(tmp_path: Path) -> None:
    """Calling a dedicated image handler before confirmation must fail this test."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("paid_image", handler_type="image")
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill="paid_image")),
        executor,
        workflows,
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "生成商品图",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.task.status == TaskStatus.WAITING_CONFIRMATION
    assert result.confirmation.action_type == "generate_paid_assets"
    assert result.agent_state.steps[0].status == "waiting_confirmation"
    assert executor.calls == []
    assert session.scalar(select(func.count()).select_from(ConfirmationRequest)) == 1
    session.close()


def test_retryable_failure_does_not_advance_the_step_index(tmp_path: Path) -> None:
    """Advancing past a step whose output was not durably returned must fail this test."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("unstable")
    executor = FakeExecutor(skills, errors={"unstable": RuntimeError("temporary")})
    orchestrator = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill="unstable")),
        executor,
        workflows,
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "执行不稳定步骤",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.task.status == TaskStatus.NEEDS_ATTENTION
    assert result.agent_state.next_step_index == 0
    assert result.agent_state.steps[0].status == "failed_retryable"
    assert result.executed_steps == []
    session.close()


def test_unrecoverable_registry_failure_stops_and_fails_parent_task(tmp_path: Path) -> None:
    """Leaking an allow-list/executor mismatch instead of closing the run must fail this test."""
    session, conversation = build_session(tmp_path)
    _skills, workflows = custom_registries("registered_but_unavailable")
    executor = FakeExecutor(SkillRegistry())
    orchestrator = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill="registered_but_unavailable")),
        executor,
        workflows,
    )

    result = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "执行已失效的注册步骤",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.task.status == TaskStatus.FAILED
    assert result.agent_state.next_step_index == 0
    assert result.agent_state.steps[0].status == "failed"
    assert result.executed_steps == []
    saved_run = session.scalar(select(TaskRun).where(TaskRun.task_id == result.task.id))
    assert saved_run is not None and saved_run.status == RunStatus.FAILED
    session.close()


def test_crash_after_external_result_never_replays_running_step(tmp_path: Path) -> None:
    """A post-call commit failure must leave a durable in-flight marker, not replay work."""
    session, conversation = build_session(tmp_path)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    gateway = FakeGateway(
        intent(suggested_skill="product_data_prepare"),
        {
            "product": {"name": "保温杯"},
            "attributes": {},
            "evidence": ["用户输入"],
            "missing_fields": [],
        },
    )
    skills = create_default_registry()
    orchestrator = build_orchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        product_data_only_workflows(skills),
    )
    injected = {"raised": False}

    def fail_first_post_call_commit(current_session) -> None:
        if len(gateway.requests) == 2 and not injected["raised"]:
            injected["raised"] = True
            raise RuntimeError("simulated process loss before result commit")

    event.listen(session, "before_commit", fail_first_post_call_commit)
    with pytest.raises(RuntimeError, match="simulated process loss"):
        orchestrator.handle_message(
            conversation.id,
            "pilot",
            "整理商品资料",
            ModelMode.MANUAL_GLM,
            "low",
        )
    task_id = session.scalar(select(Task.id))
    session.close()

    with factory() as recovered:
        task = recovered.scalar(select(Task))
        assert task is not None
        task_id = task.id
        pre_resume = AgentState.model_validate(task.input_json["agent_state"])
        assert pre_resume.steps[1].status == "running"
        assert task.status == TaskStatus.RUNNING
        assert recovered.scalar(select(func.count()).select_from(SkillRun)) == 1
        assert recovered.scalar(select(SkillRun.skill_name)) == "intent_extract"
        resumed = build_orchestrator(
            recovered,
            gateway,
            SkillExecutor(recovered, skills, gateway),
            create_default_workflow_registry(skills),
        ).resume(task_id, "pilot")

        assert resumed.task.status == TaskStatus.NEEDS_ATTENTION
        assert resumed.agent_state.steps[1].status == "possibly_billed"
        assert len(gateway.requests) == 2
        saved_run = recovered.scalar(select(TaskRun).where(TaskRun.task_id == task_id))
        assert saved_run is not None and saved_run.status == RunStatus.INTERRUPTED


def test_confirmation_step_and_task_roll_back_together_on_commit_failure(
    tmp_path: Path,
) -> None:
    """A confirmation must never persist separately from its step and Task status."""
    session, conversation = build_session(tmp_path)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    skills, workflows = custom_registries("paid_image", handler_type="image")
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill="paid_image")),
        executor,
        workflows,
    )

    def fail_confirmation_commit(current_session) -> None:
        if any(
            isinstance(item, ConfirmationRequest)
            for item in current_session.identity_map.values()
        ):
            raise RuntimeError("simulated confirmation commit failure")

    event.listen(session, "before_commit", fail_confirmation_commit)
    with pytest.raises(RuntimeError, match="confirmation commit failure"):
        orchestrator.handle_message(
            conversation.id,
            "pilot",
            "生成商品图",
            ModelMode.MANUAL_GLM,
            "low",
        )
    session.close()

    with factory() as recovered:
        assert recovered.scalar(select(func.count()).select_from(Task)) == 1
        task = recovered.scalar(select(Task))
        assert task.status == TaskStatus.RUNNING
        assert task.input_json["intent_route"]["status"] == "running"
        assert "agent_state" not in task.input_json
        run = recovered.scalar(select(TaskRun))
        assert run is not None and run.status == RunStatus.RUNNING
        assert recovered.scalar(select(func.count()).select_from(ConfirmationRequest)) == 0


def test_resume_finishes_existing_parent_run_when_cursor_is_at_end(tmp_path: Path) -> None:
    """A crash after cursor persistence must not strand or duplicate the parent TaskRun."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0")
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="finish interrupted terminal run",
        skill_name="custom_workflow",
    )
    task_run = TaskRepository(session).start_run(task.id)
    state = AgentState(
        goal="finish",
        scenario="general",
        entities={},
        missing_fields=[],
        workflow_key="custom_workflow",
        steps=[
            AgentStepState(
                step_key="step-0",
                skill_name="safe_0",
                status="completed",
                input={"text": "finish"},
                output={"value": "done"},
                idempotency_key=f"{task.id}:step-0:v1",
            )
        ],
        next_step_index=1,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    session.add(
        SkillRun(
            task_run_id=task_run.id,
            skill_name="safe_0",
            skill_version="1.0.0",
            risk_level=RiskLevel.LOW,
            input_json={
                "text": "finish",
                AGENT_EXECUTION_METADATA_KEY: {
                    "step_key": "step-0",
                    "idempotency_key": f"{task.id}:step-0:v1",
                    "skill_version": "1.0.0",
                },
            },
            output_json={"value": "done"},
            status=RunStatus.COMPLETED,
        )
    )
    session.commit()
    executor = FakeExecutor(skills)

    result = build_orchestrator(
        session,
        FakeGateway(),
        executor,
        workflows,
    ).resume(task.id, "pilot")

    assert result.task.status == TaskStatus.COMPLETED
    assert executor.calls == []
    runs = list(session.scalars(select(TaskRun).where(TaskRun.task_id == task.id)))
    assert len(runs) == 1
    assert runs[0].status == RunStatus.COMPLETED
    assert runs[0].finished_at is not None
    session.close()


@pytest.mark.parametrize(
    ("task_skill_name", "state_index", "replacement_step"),
    [
        ("different_workflow", 0, "step-0"),
        ("custom_workflow", 2, "step-0"),
        ("custom_workflow", 0, "replacement-step"),
    ],
)
def test_resume_rejects_tampered_workflow_binding_cursor_and_template(
    tmp_path: Path,
    task_skill_name: str,
    state_index: int,
    replacement_step: str,
) -> None:
    """Persisted plan tampering must fail the Task and active run without a Skill call."""
    session, conversation = build_session(tmp_path)
    skills, original_workflows = custom_registries("safe_0")
    workflows = original_workflows
    if replacement_step != "step-0":
        workflows = WorkflowTemplateRegistry(
            (
                WorkflowDefinition(
                    "custom_workflow",
                    (WorkflowStepDefinition(replacement_step, "safe_0"),),
                ),
            ),
            skills,
        )
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="tampered",
        skill_name=task_skill_name,
    )
    task_run = TaskRepository(session).start_run(task.id)
    state = AgentState(
        goal="tampered",
        scenario="general",
        entities={},
        missing_fields=[],
        workflow_key="custom_workflow",
        steps=[
            AgentStepState(
                step_key="step-0",
                skill_name="safe_0",
                status="queued",
                input={},
                output={},
                idempotency_key=f"{task.id}:step-0:v1",
            )
        ],
        next_step_index=state_index,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    session.commit()
    executor = FakeExecutor(skills)

    result = build_orchestrator(
        session,
        FakeGateway(),
        executor,
        workflows,
    ).resume(task.id, "pilot")

    assert result.task.status == TaskStatus.FAILED
    assert result.agent_state.steps[0].status == "failed"
    assert executor.calls == []
    assert session.get(TaskRun, task_run.id).status == RunStatus.FAILED
    session.close()


def test_completed_business_step_requires_matching_persisted_skill_run(tmp_path: Path) -> None:
    """A forged completed output without audit evidence must fail validation."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0")
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="forged completed step",
        skill_name="custom_workflow",
    )
    task_run = TaskRepository(session).start_run(task.id)
    state = AgentState(
        goal="forged",
        scenario="general",
        entities={},
        missing_fields=[],
        workflow_key="custom_workflow",
        steps=[
            AgentStepState(
                step_key="step-0",
                skill_name="safe_0",
                status="completed",
                input={"text": "forged"},
                output={"value": "forged"},
                idempotency_key=f"{task.id}:step-0:v1",
            )
        ],
        next_step_index=1,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    session.commit()
    executor = FakeExecutor(skills)

    result = build_orchestrator(
        session,
        FakeGateway(),
        executor,
        workflows,
    ).resume(task.id, "pilot")

    assert result.task.status == TaskStatus.FAILED
    assert result.agent_state.steps[0].status == "failed"
    assert session.get(TaskRun, task_run.id).status == RunStatus.FAILED
    assert executor.calls == []
    session.close()


def test_unknown_workflow_is_failed_before_waiting_confirmation_short_circuit(
    tmp_path: Path,
) -> None:
    """A waiting flag must not bypass validation of the persisted workflow binding."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0")
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="unknown workflow",
        skill_name="removed_workflow",
    )
    state = AgentState(
        goal="unknown",
        scenario="general",
        entities={},
        missing_fields=["product"],
        workflow_key="removed_workflow",
        steps=[
            AgentStepState(
                step_key="removed-step",
                skill_name="safe_0",
                status="waiting_confirmation",
                input={},
                output={},
                idempotency_key=f"{task.id}:removed-step:v1",
            )
        ],
        next_step_index=0,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    task.status = TaskStatus.WAITING_CONFIRMATION
    session.commit()
    executor = FakeExecutor(skills)

    result = build_orchestrator(
        session,
        FakeGateway(),
        executor,
        workflows,
    ).resume(task.id, "pilot")

    assert result.task.status == TaskStatus.FAILED
    assert result.agent_state.steps[0].status == "failed"
    assert session.scalar(select(TaskRun).where(TaskRun.task_id == task.id)).status == RunStatus.FAILED
    assert executor.calls == []
    session.close()


@pytest.mark.parametrize(
    "mutation",
    ["metadata", "version", "business_input", "duplicate", "conflicting_output"],
)
def test_completed_step_requires_exactly_one_fully_matching_skill_run(
    tmp_path: Path,
    mutation: str,
) -> None:
    """Wrong metadata/version/input or duplicate evidence must not validate completion."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0")
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="strict evidence",
        skill_name="custom_workflow",
    )
    task_run = TaskRepository(session).start_run(task.id)
    key = f"{task.id}:step-0:v1"
    state = AgentState(
        goal="audit",
        scenario="general",
        entities={},
        missing_fields=[],
        workflow_key="custom_workflow",
        steps=[
            AgentStepState(
                step_key="step-0",
                skill_name="safe_0",
                status="completed",
                input={"text": "audit"},
                output={"value": "done"},
                idempotency_key=key,
            )
        ],
        next_step_index=1,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    metadata = {
        "step_key": "wrong-step" if mutation == "metadata" else "step-0",
        "idempotency_key": "wrong-key" if mutation == "metadata" else key,
        "skill_version": "1.0.0",
    }
    evidence = SkillRun(
        task_run_id=task_run.id,
        skill_name="safe_0",
        skill_version="9.0.0" if mutation == "version" else "1.0.0",
        risk_level=RiskLevel.LOW,
        input_json={
            "text": "wrong" if mutation == "business_input" else "audit",
            "_agent_execution": metadata,
        },
        output_json={"value": "done"},
        status=RunStatus.COMPLETED,
    )
    session.add(evidence)
    if mutation in {"duplicate", "conflicting_output"}:
        session.flush()
        session.add(
            SkillRun(
                task_run_id=task_run.id,
                skill_name="safe_0",
                skill_version="1.0.0",
                risk_level=RiskLevel.LOW,
                input_json={
                    "text": "audit",
                    "_agent_execution": metadata,
                },
                output_json={
                    "value": "conflict" if mutation == "conflicting_output" else "done"
                },
                status=RunStatus.COMPLETED,
            )
        )
    session.commit()

    result = build_orchestrator(
        session,
        FakeGateway(),
        FakeExecutor(skills),
        workflows,
    ).resume(task.id, "pilot")

    assert result.task.status == TaskStatus.FAILED
    assert result.agent_state.steps[0].status == "failed"
    assert session.get(TaskRun, task_run.id).status == RunStatus.FAILED
    session.close()


def test_completed_intent_step_without_skill_run_evidence_is_rejected(tmp_path: Path) -> None:
    """Intent completion must not retain the former no-evidence exemption."""
    session, conversation = build_session(tmp_path)
    skills = create_default_registry()
    workflows = product_data_only_workflows(skills)
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="forged intent",
        skill_name="product_data_workflow",
    )
    task_run = TaskRepository(session).start_run(task.id)
    key = f"{task.id}:intent-extract:v1"
    intent_output = intent(suggested_skill="product_data_prepare")
    state = AgentState(
        goal=intent_output["goal"],
        scenario="manufacturing",
        entities=intent_output["entities"],
        missing_fields=[],
        workflow_key="product_data_workflow",
        steps=[
            AgentStepState(
                step_key="intent-extract",
                skill_name="intent_extract",
                status="completed",
                input={"text": "forged"},
                output=intent_output,
                idempotency_key=key,
            ),
            AgentStepState(
                step_key="prepare-product-data",
                skill_name="product_data_prepare",
                status="queued",
                input={},
                output={},
                idempotency_key=f"{task.id}:prepare-product-data:v1",
            ),
        ],
        next_step_index=1,
    )
    task.input_json = {"agent_state": state.model_dump(mode="json")}
    session.commit()

    result = build_orchestrator(
        session,
        FakeGateway(),
        SkillExecutor(session, skills, FakeGateway()),
        workflows,
    ).resume(task.id, "pilot")

    assert result.task.status == TaskStatus.FAILED
    assert result.agent_state.steps[1].status == "failed"
    assert session.get(TaskRun, task_run.id).status == RunStatus.FAILED
    session.close()


def test_repeated_skill_steps_create_distinct_metadata_bound_evidence(tmp_path: Path) -> None:
    """Two steps using one Skill must not share a single completion record."""
    session, conversation = build_session(tmp_path)
    skills = SkillRegistry()
    skills.register(
        SkillDefinition(
            name="repeatable",
            title="repeatable",
            version="1.0.0",
            risk_level=RiskLevel.LOW,
            input_model=FakeInput,
            output_model=FakeOutput,
            default_model_mode=ModelMode.MANUAL_GLM,
            instructions="Return JSON.",
        )
    )
    workflows = WorkflowTemplateRegistry(
        (
            WorkflowDefinition(
                "repeat_workflow",
                (
                    WorkflowStepDefinition("first-repeat", "repeatable"),
                    WorkflowStepDefinition("second-repeat", "repeatable"),
                ),
            ),
        ),
        skills,
    )
    result = build_orchestrator(
        session,
        FakeGateway(intent(suggested_skill="repeatable")),
        FakeExecutor(skills),
        workflows,
    ).handle_message(
        conversation.id,
        "pilot",
        "运行两个重复 Skill 步骤",
        ModelMode.MANUAL_GLM,
        "low",
    )

    assert result.task.status == TaskStatus.COMPLETED
    runs = list(
        session.scalars(
            select(SkillRun)
            .where(SkillRun.skill_name == "repeatable")
            .order_by(SkillRun.id)
        )
    )
    assert len(runs) == 2
    assert {
        run.input_json["_agent_execution"]["step_key"] for run in runs
    } == {"first-repeat", "second-repeat"}
    assert len(
        {run.input_json["_agent_execution"]["idempotency_key"] for run in runs}
    ) == 2
    session.close()

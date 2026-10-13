from __future__ import annotations

import base64
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock, Thread
from types import SimpleNamespace

from sqlalchemy import event, select
from sqlalchemy.orm import sessionmaker
from pydantic import BaseModel

from app.domain.agent_schemas import AgentState, AgentStepState
from app.domain.enums import ConfirmationStatus, ModelMode, RunStatus, TaskStatus
from app.domain.models import ConfirmationRequest, ImageCall, SkillRun, Task, User
from app.repositories.tasks import TaskRepository
from app.services.agent_orchestrator import AgentOrchestrator
from app.services.confirmation_gate import ConfirmationGate
from app.services.skill_registry import SkillExecutor, create_default_registry
from app.services.workflow_registry import (
    WorkflowDefinition,
    WorkflowStepDefinition,
    WorkflowTemplateRegistry,
)


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"agent-generated-image"


class ExplodingGateway:
    def __init__(self) -> None:
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        raise AssertionError("the dedicated image path must not call the text model")


class FakeImages:
    def __init__(self) -> None:
        self.generate_requests: list[dict] = []

    def generate(self, **kwargs):
        self.generate_requests.append(kwargs)
        return SimpleNamespace(
            id="image-response-1",
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage={"generated_images": 1},
        )


class RetryableImageError(RuntimeError):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"image endpoint returned {status_code}")
        self.status_code = status_code


class FailingThenSuccessfulImages(FakeImages):
    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures

    def generate(self, **kwargs):
        self.generate_requests.append(kwargs)
        if self.failures:
            self.failures -= 1
            raise RetryableImageError(503)
        return SimpleNamespace(
            id="image-response-after-retry",
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage={"generated_images": 1},
        )


class RejectingImageOutput(BaseModel):
    required_after_provider_response: str


class ResponseWithFailingId:
    data = [SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())]
    usage = {"generated_images": 1}

    @property
    def id(self):
        raise TimeoutError("lazy response id lookup failed")


class ResponseIdFailureImages(FakeImages):
    def generate(self, **kwargs):
        self.generate_requests.append(kwargs)
        return ResponseWithFailingId()


class BlockingFirstImages(FakeImages):
    def __init__(self) -> None:
        super().__init__()
        self.first_call_started = Event()
        self.release_first_call = Event()
        self._lock = Lock()

    def generate(self, **kwargs):
        with self._lock:
            self.generate_requests.append(kwargs)
            call_number = len(self.generate_requests)
        if call_number == 1:
            self.first_call_started.set()
            assert self.release_first_call.wait(10), "timed out waiting to release provider"
        return SimpleNamespace(
            id=f"concurrent-image-response-{call_number}",
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage={"generated_images": 1},
        )


def build_image_workflow(tmp_path: Path):
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.models import Base, Conversation
    from app.services.agent_image_handler import AgentImageHandler
    from app.services.image_service import ImageService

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
    conversation = Conversation(
        user_id="pilot",
        title="生图编排测试",
        active_model_mode=ModelMode.MANUAL_GLM,
    )
    session.add(conversation)
    session.flush()

    skills = create_default_registry()
    workflow = WorkflowDefinition(
        "image_only_workflow",
        (WorkflowStepDefinition("generate-product-image", "product_image_generate"),),
    )
    workflows = WorkflowTemplateRegistry((workflow,), skills)
    task = TaskRepository(session).create(
        user_id="pilot",
        conversation_id=conversation.id,
        title="生成一个已规划的商品主图",
        skill_name=workflow.key,
    )
    step = AgentStepState(
        step_key="generate-product-image",
        skill_name="product_image_generate",
        status="queued",
        idempotency_key=f"{task.id}:generate-product-image:v1",
    )
    state = AgentState(
        goal="为保温杯生成白底主图",
        scenario="manufacturing",
        entities={
            "main_images": [
                {
                    "slot_key": "main-1",
                    "purpose": "白底商品主图",
                    "source_strategy": "generate",
                    "prompt_brief": "白底保温杯，保持真实商品结构",
                }
            ],
            "detail_images": [],
            "sku_images": [],
        },
        missing_fields=[],
        workflow_key=workflow.key,
        steps=[step],
        next_step_index=0,
    )
    task.input_json = {
        "agent_state": state.model_dump(mode="json"),
        "execution": {"model_mode": "manual-glm", "reasoning_effort": "low"},
    }
    session.commit()
    gateway = ExplodingGateway()
    images = FakeImages()
    image_service = ImageService(
        SimpleNamespace(images=images),
        settings,
        session,
        sleep=lambda _delay: None,
    )
    orchestrator = AgentOrchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        workflows,
        ConfirmationGate(session),
        image_handler=AgentImageHandler(session, image_service, skills),
        safety_identifier_factory=lambda user_id: f"safe-{user_id}",
    )
    return settings, session, task, gateway, images, orchestrator


def build_orchestrator_for_session(session, settings, images):
    from app.services.agent_image_handler import AgentImageHandler
    from app.services.image_service import ImageService

    skills = create_default_registry()
    workflow = WorkflowDefinition(
        "image_only_workflow",
        (WorkflowStepDefinition("generate-product-image", "product_image_generate"),),
    )
    workflows = WorkflowTemplateRegistry((workflow,), skills)
    gateway = ExplodingGateway()
    return AgentOrchestrator(
        session,
        gateway,
        SkillExecutor(session, skills, gateway),
        workflows,
        ConfirmationGate(session),
        image_handler=AgentImageHandler(
            session,
            ImageService(
                SimpleNamespace(images=images),
                settings,
                session,
                sleep=lambda _delay: None,
            ),
            skills,
        ),
        safety_identifier_factory=lambda user_id: f"safe-{user_id}",
    )


def test_image_workflow_pauses_on_one_planned_slot_without_charge(tmp_path: Path) -> None:
    """Passing an unplanned/raw payload through the paid gate would hide what gets billed."""
    _settings, session, task, gateway, images, orchestrator = build_image_workflow(tmp_path)

    result = orchestrator.resume(task.id, "pilot")

    assert result.task.status == TaskStatus.WAITING_CONFIRMATION
    assert result.confirmation.action_type == "generate_paid_assets"
    assert result.confirmation.payload_json["input"] == {
        "task_id": task.id,
        "slot_key": "main-1",
        "prompt": "白底保温杯，保持真实商品结构",
        "size": "1024x1024",
        "quality": "medium",
        "reference_file_ids": [],
    }
    assert result.confirmation.payload_json["slot_idempotency_key"] == (
        f"{task.id}:generate-product-image:v1:main-1"
    )
    assert result.agent_state.steps[0].status == "waiting_confirmation"
    assert gateway.requests == []
    assert images.generate_requests == []
    assert session.scalar(select(ImageCall)) is None
    session.close()


def test_approved_image_confirmation_is_consumed_on_resume_exactly_once(
    tmp_path: Path,
) -> None:
    """Immediate execution on approval or replay on a second resume would double-charge."""
    _settings, session, task, gateway, images, orchestrator = build_image_workflow(tmp_path)
    waiting = orchestrator.resume(task.id, "pilot")

    approved = orchestrator.handle_pending_turn(
        task.conversation_id,
        "pilot",
        "确认执行",
        user_message_id="approve-image-1",
    )

    assert approved.task.status == TaskStatus.QUEUED
    assert approved.agent_state.steps[0].status == "waiting_confirmation"
    assert images.generate_requests == []

    generated = orchestrator.resume(task.id, "pilot")
    image_call = session.scalar(select(ImageCall).where(ImageCall.task_id == task.id))
    image_skill_run = session.scalar(
        select(SkillRun).where(SkillRun.skill_name == "product_image_generate")
    )
    confirmation = session.get(ConfirmationRequest, waiting.confirmation.id)

    assert len(images.generate_requests) == 1
    assert image_call is not None
    assert image_call.accepted is False
    assert image_call.review_status == "pending"
    assert image_call.task_run_id is not None
    assert image_skill_run is not None and image_skill_run.status == RunStatus.COMPLETED
    assert generated.task.status == TaskStatus.COMPLETED
    assert generated.agent_state.steps[0].status == "completed"
    assert generated.agent_state.steps[0].output["image_call_id"] == image_call.id
    assert confirmation.status == ConfirmationStatus.APPROVED
    assert confirmation.payload_json["consumed_by_step"] == "generate-product-image"
    assert confirmation.payload_json["consumed_idempotency_key"] == (
        f"{task.id}:generate-product-image:v1:main-1"
    )
    # 业务步骤未重放：唯一的新模型请求是无任务上下文的完成态自然语言总结
    assert len(gateway.requests) == 1
    assert gateway.requests[0].task_run_id is None
    assert gateway.requests[0].skill_run_id is None

    repeated = orchestrator.resume(task.id, "pilot")

    assert repeated.task.status == TaskStatus.COMPLETED
    assert len(images.generate_requests) == 1
    assert session.scalars(select(ImageCall)).all() == [image_call]
    session.close()


def test_image_handler_rejects_direct_call_without_matching_approval(
    tmp_path: Path,
) -> None:
    """A caller bypassing the orchestrator must not reach the paid image client."""
    from app.services.agent_image_handler import ImageApprovalRequired

    _settings, session, task, gateway, images, orchestrator = build_image_workflow(tmp_path)
    state = AgentState.model_validate(task.input_json["agent_state"])
    step = state.steps[0]
    step.input = orchestrator.image_handler.prepare_step_input(
        task,
        step,
        orchestrator._payload_for_step(state, step),
    )
    task_run = TaskRepository(session).start_run(task.id)

    try:
        orchestrator.image_handler.generate_step(task, task_run, step, "pilot")
    except ImageApprovalRequired:
        pass
    else:
        raise AssertionError("image generation without approval must be rejected")

    assert images.generate_requests == []
    assert gateway.requests == []
    assert session.scalar(select(SkillRun)) is None
    session.close()


def test_response_received_then_local_persistence_failure_is_never_replayed(
    tmp_path: Path,
) -> None:
    """Treating a post-response failure as retryable can charge the same slot twice."""
    _settings, session, task, gateway, images, orchestrator = build_image_workflow(tmp_path)
    waiting = orchestrator.resume(task.id, "pilot")
    ConfirmationGate(session).approve(
        waiting.confirmation.id,
        version=waiting.confirmation.version,
        actor_id="pilot",
        idempotency_key="approve-persistence-failure",
    )
    session.commit()

    def fail_after_response(*_args, **_kwargs):
        raise OSError("simulated local file persistence failure")

    image_service = orchestrator.image_handler.image_service
    original_save = image_service.file_store.save_generated
    image_service.file_store.save_generated = fail_after_response

    failed = orchestrator.resume(task.id, "pilot")

    assert len(images.generate_requests) == 1
    assert failed.task.status == TaskStatus.NEEDS_ATTENTION
    assert failed.agent_state.steps[0].status == "possibly_billed"
    assert failed.task.error_json["code"] == "image_possibly_billed"
    assert session.scalar(select(ImageCall)) is None

    image_service.file_store.save_generated = original_save
    repeated = orchestrator.resume(task.id, "pilot")

    assert repeated.task.status == TaskStatus.NEEDS_ATTENTION
    assert repeated.agent_state.steps[0].status == "possibly_billed"
    assert len(images.generate_requests) == 1
    assert gateway.requests == []
    session.close()


def test_pre_response_transient_failure_waits_for_explicit_retry(
    tmp_path: Path,
) -> None:
    """An exhausted transient call must close its evidence and never retry implicitly."""
    _settings, session, task, gateway, _images, orchestrator = build_image_workflow(tmp_path)
    images = FailingThenSuccessfulImages(failures=3)
    orchestrator.image_handler.image_service.client = SimpleNamespace(images=images)
    waiting = orchestrator.resume(task.id, "pilot")
    ConfirmationGate(session).approve(
        waiting.confirmation.id,
        version=waiting.confirmation.version,
        actor_id="pilot",
        idempotency_key="approve-transient-failure",
    )
    session.commit()

    failed = orchestrator.resume(task.id, "pilot")
    failed_skill_run = session.scalar(
        select(SkillRun).where(SkillRun.skill_name == "product_image_generate")
    )

    assert len(images.generate_requests) == 3
    assert failed.task.status == TaskStatus.NEEDS_ATTENTION
    assert failed.agent_state.steps[0].status == "failed_retryable"
    assert failed_skill_run is not None and failed_skill_run.status == RunStatus.FAILED
    assert session.scalar(select(ImageCall)) is None

    generated = orchestrator.resume(task.id, "pilot")

    assert generated.task.status == TaskStatus.COMPLETED
    assert generated.agent_state.steps[0].status == "completed"
    assert len(images.generate_requests) == 4
    assert session.scalar(select(ImageCall)) is not None
    # 业务步骤未重放：唯一的新模型请求是任务完成后的自然语言总结（无任务上下文）
    assert len(gateway.requests) == 1
    assert gateway.requests[0].task_run_id is None
    assert gateway.requests[0].skill_run_id is None
    session.close()


def test_output_validation_failure_after_response_is_never_retryable(
    tmp_path: Path,
) -> None:
    """Output validation runs after a paid response and must never invite replay."""
    _settings, session, task, gateway, images, orchestrator = build_image_workflow(tmp_path)
    definition = orchestrator.image_handler.skill_registry.get("product_image_generate")
    orchestrator.image_handler.skill_registry._definitions["product_image_generate"] = replace(
        definition,
        output_model=RejectingImageOutput,
    )
    waiting = orchestrator.resume(task.id, "pilot")
    ConfirmationGate(session).approve(
        waiting.confirmation.id,
        version=waiting.confirmation.version,
        actor_id="pilot",
        idempotency_key="approve-invalid-downstream-output",
    )
    session.commit()

    failed = orchestrator.resume(task.id, "pilot")

    assert len(images.generate_requests) == 1
    assert failed.task.status == TaskStatus.NEEDS_ATTENTION
    assert failed.agent_state.steps[0].status == "possibly_billed"
    assert failed.task.error_json["code"] == "image_possibly_billed"

    repeated = orchestrator.resume(task.id, "pilot")

    assert repeated.task.status == TaskStatus.NEEDS_ATTENTION
    assert repeated.agent_state.steps[0].status == "possibly_billed"
    assert len(images.generate_requests) == 1
    assert gateway.requests == []
    session.close()


def test_response_id_accessor_failure_is_possibly_billed_and_never_replayed(
    tmp_path: Path,
) -> None:
    """A lazy response property is downstream of a paid provider response."""
    _settings, session, task, gateway, _images, orchestrator = build_image_workflow(tmp_path)
    images = ResponseIdFailureImages()
    orchestrator.image_handler.image_service.client = SimpleNamespace(images=images)
    waiting = orchestrator.resume(task.id, "pilot")
    ConfirmationGate(session).approve(
        waiting.confirmation.id,
        version=waiting.confirmation.version,
        actor_id="pilot",
        idempotency_key="approve-response-id-failure",
    )
    session.commit()

    failed = orchestrator.resume(task.id, "pilot")

    assert len(images.generate_requests) == 1
    assert failed.task.status == TaskStatus.NEEDS_ATTENTION
    assert failed.agent_state.steps[0].status == "possibly_billed"
    assert failed.task.error_json["code"] == "image_possibly_billed"

    repeated = orchestrator.resume(task.id, "pilot")

    assert repeated.task.status == TaskStatus.NEEDS_ATTENTION
    assert repeated.agent_state.steps[0].status == "possibly_billed"
    assert len(images.generate_requests) == 1
    assert gateway.requests == []
    session.close()


def test_two_stale_resumes_share_one_deterministic_image_execution_claim(
    tmp_path: Path,
) -> None:
    """Two sessions holding approved stale state must never both call the provider."""
    settings, setup_session, task, _gateway, _images, setup_orchestrator = (
        build_image_workflow(tmp_path)
    )
    waiting = setup_orchestrator.resume(task.id, "pilot")
    ConfirmationGate(setup_session).approve(
        waiting.confirmation.id,
        version=waiting.confirmation.version,
        actor_id="pilot",
        idempotency_key="approve-concurrent-image",
    )
    setup_session.commit()
    task_id = task.id
    factory = sessionmaker(bind=setup_session.get_bind(), expire_on_commit=False)
    setup_session.close()

    images = BlockingFirstImages()
    first_session = factory()
    stale_session = factory()
    first_orchestrator = build_orchestrator_for_session(first_session, settings, images)
    stale_orchestrator = build_orchestrator_for_session(stale_session, settings, images)
    # Load the second session before the winner changes the persisted workflow state.
    stale_task = TaskRepository(stale_session).get_for_user(task_id, "pilot")
    assert stale_task.status == TaskStatus.QUEUED
    stale_task.input_json = {
        **stale_task.input_json,
        "stale_resume_marker": True,
    }
    second_flush_started = Event()

    def observe_stale_flush(_session, _flush_context, _instances) -> None:
        if images.first_call_started.is_set():
            second_flush_started.set()

    event.listen(stale_session, "before_flush", observe_stale_flush)
    results = []
    errors = []

    def invoke(orchestrator) -> None:
        try:
            results.append(orchestrator.resume(task_id, "pilot"))
        except Exception as error:  # pragma: no cover - asserted below
            errors.append(error)

    first = Thread(target=invoke, args=(first_orchestrator,))
    stale = Thread(target=invoke, args=(stale_orchestrator,))
    first.start()
    assert images.first_call_started.wait(10), "winner never reached the provider"
    stale.start()
    assert second_flush_started.wait(10), "stale resume never reached the claim boundary"
    images.release_first_call.set()
    first.join(10)
    stale.join(10)

    assert not first.is_alive() and not stale.is_alive()
    assert errors == []
    assert len(results) == 2
    assert len(images.generate_requests) == 1
    first_session.close()
    stale_session.close()

    with factory() as verification:
        calls = list(
            verification.scalars(
                select(ImageCall).where(ImageCall.task_id == task_id)
            )
        )
        completed_claims = list(
            verification.scalars(
                select(SkillRun).where(
                    SkillRun.skill_name == "product_image_generate",
                    SkillRun.status == RunStatus.COMPLETED,
                )
            )
        )
        assert len(calls) == 1
        assert len(completed_claims) == 1

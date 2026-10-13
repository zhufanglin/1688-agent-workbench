from __future__ import annotations

from datetime import timedelta

import app.services.confirmation_gate as confirmation_gate
from pydantic import BaseModel
from sqlalchemy import func, select

from app.domain.agent_schemas import AgentState
from app.domain.enums import ModelMode, RiskLevel, TaskStatus
from app.domain.models import ConfirmationRequest, Task, utc_now
from app.repositories.tasks import TaskRepository
from app.services.skill_registry import SkillDefinition, SkillRegistry, create_default_registry
from app.services.workflow_registry import WorkflowDefinition, WorkflowStepDefinition, WorkflowTemplateRegistry

from test_agent_orchestrator import (
    FakeGateway,
    FakeExecutor,
    build_orchestrator,
    build_session,
    custom_registries,
    product_data_only_workflows,
)


class QuantityInput(BaseModel):
    purchase_quantity: int


class QuantityOutput(BaseModel):
    value: str


def quantity_registries() -> tuple[SkillRegistry, WorkflowTemplateRegistry]:
    skills = SkillRegistry()
    skills.register(
        SkillDefinition(
            name="purchase_prepare",
            title="采购清单",
            version="1.0.0",
            risk_level=RiskLevel.LOW,
            input_model=QuantityInput,
            output_model=QuantityOutput,
            default_model_mode=ModelMode.MANUAL_GLM,
            instructions="Return JSON.",
        )
    )
    workflows = WorkflowTemplateRegistry(
        (
            WorkflowDefinition(
                "custom_workflow",
                (WorkflowStepDefinition("step-0", "purchase_prepare"),),
            ),
        ),
        skills,
    )
    return skills, workflows


def test_literal_confirmation_commands_are_the_only_accepted_commands() -> None:
    """Accepting acknowledgements or model prose would bypass the confirmation boundary."""
    parser = getattr(confirmation_gate, "parse_confirmation_command", None)

    assert callable(parser)
    assert parser("  确认执行  ") == "approve"
    assert parser("拒绝执行：价格太高") == "reject"
    assert parser("好的") is None
    assert parser("继续看看") is None
    assert parser("模型建议确认执行") is None


def test_confirmation_command_with_zero_or_multiple_pending_items_asks_for_clarification(
    tmp_path,
) -> None:
    """Resolving an arbitrary confirmation when the chat target is ambiguous is unsafe."""
    session, conversation = build_session(tmp_path)
    skills, workflows = custom_registries("safe_0")
    orchestrator = build_orchestrator(session, FakeGateway(), FakeExecutor(skills), workflows)
    pending_turn = getattr(orchestrator, "handle_pending_turn", None)

    assert callable(pending_turn)
    zero = pending_turn(
        conversation.id,
        "pilot",
        "确认执行",
        user_message_id="message-zero",
    )
    assert zero.needs_clarification is True
    assert zero.message["type"] == "question"

    first = TaskRepository(session).create(
        user_id="pilot", conversation_id=conversation.id, title="first"
    )
    second = TaskRepository(session).create(
        user_id="pilot", conversation_id=conversation.id, title="second"
    )
    gate = confirmation_gate.ConfirmationGate(session)
    for task in (first, second):
        gate.request(
            task_id=task.id,
            user_id="pilot",
            action_type="submit_purchase",
            risk_level=RiskLevel.HIGH,
            summary="提交采购",
            payload={},
            expires_at=utc_now() + timedelta(hours=1),
        )
    session.commit()

    multiple = pending_turn(
        conversation.id,
        "pilot",
        "确认执行",
        user_message_id="message-multiple",
    )

    assert multiple.needs_clarification is True
    assert multiple.message["type"] == "question"
    assert {item.status.value for item in session.scalars(select(ConfirmationRequest))} == {"pending"}
    assert {first.status, second.status} == {TaskStatus.WAITING_CONFIRMATION}
    session.close()


def test_missing_purchase_quantity_merges_into_the_same_task_and_resumes(
    tmp_path,
) -> None:
    """Creating a new task or resuming before the missing field is recorded is a regression."""
    session, conversation = build_session(tmp_path)
    skills, workflows = quantity_registries()
    gateway = FakeGateway(
        {
            "scenario": "sourcing",
            "goal": "采购保温杯",
            "entities": {"item": "保温杯"},
            "missing_fields": ["purchase_quantity"],
            "suggested_skill": "purchase_prepare",
        },
        {"purchase_quantity": 500},
    )
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(session, gateway, executor, workflows)

    waiting = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "采购保温杯",
        model_mode=ModelMode.MANUAL_GLM,
        reasoning_effort="low",
    )
    confirmation_id = waiting.confirmation.id
    task_id = waiting.task.id

    resumed = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "采购 500 件",
        user_message_id="user-message-quantity",
    )
    saved = AgentState.model_validate(session.get(Task, task_id).input_json["agent_state"])
    confirmation = session.get(ConfirmationRequest, confirmation_id)

    assert resumed.task.id == task_id
    assert session.scalar(select(func.count()).select_from(Task)) == 1
    assert saved.entities["purchase_quantity"] == 500
    assert saved.missing_fields == []
    assert confirmation.version == 2
    assert confirmation.missing_fields_json == []
    assert resumed.task.status == TaskStatus.COMPLETED
    assert executor.calls == [("purchase_prepare", task_id, executor.calls[0][2])]
    extraction_request = gateway.requests[1]
    assert extraction_request.model_mode.value == "manual-glm"
    assert extraction_request.input_items[-1]["content"] == '{"text":"采购 500 件","required_fields":["purchase_quantity"]}'
    session.close()


def test_literal_rejection_precedes_information_extraction(tmp_path) -> None:
    """Routing an explicit rejection through Mini could execute a task the user cancelled."""
    session, conversation = build_session(tmp_path)
    skills, workflows = quantity_registries()
    gateway = FakeGateway(
        {
            "scenario": "sourcing",
            "goal": "采购保温杯",
            "entities": {"item": "保温杯"},
            "missing_fields": ["purchase_quantity"],
            "suggested_skill": "purchase_prepare",
        },
        {"purchase_quantity": 500},
    )
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(session, gateway, executor, workflows)
    waiting = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "采购保温杯",
        ModelMode.MANUAL_GLM,
        "low",
    )
    confirmation_id = waiting.confirmation.id
    request_count_before_rejection = len(gateway.requests)

    rejected = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "拒绝执行：不要采购",
        user_message_id="user-message-rejection",
    )
    confirmation = session.get(ConfirmationRequest, confirmation_id)

    assert rejected.task.status == TaskStatus.FAILED
    assert confirmation.status.value == "rejected"
    assert confirmation.rejection_reason == "不要采购"
    assert len(gateway.requests) == request_count_before_rejection
    assert executor.calls == []
    session.close()


def test_semantic_product_source_reply_resumes_without_rejection(tmp_path) -> None:
    """A free-form intent label (“需整理资料的商品名称”) is normalized to the Skill's
    real ``text`` input field so the follow-up product description is accepted
    instead of being rejected as an unrequested field."""
    session, conversation = build_session(tmp_path)
    skills = create_default_registry()
    gateway = FakeGateway(
        {
            "scenario": "manufacturing",
            "goal": "整理保温杯商品资料",
            "entities": {"category": "保温杯"},
            "missing_fields": ["需整理资料的商品名称"],
            "suggested_skill": "product_data_prepare",
        },
        {"text": "商品是：316L 不锈钢保温杯，容量 500ml，品牌“北纬”，磨砂黑。"},
    )
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        gateway,
        executor,
        product_data_only_workflows(skills),
    )

    waiting = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "帮我整理一个商品的资料",
        model_mode=ModelMode.MANUAL_GLM,
        reasoning_effort="low",
    )

    assert waiting.task.status == TaskStatus.WAITING_CONFIRMATION
    assert waiting.confirmation.action_type == "provide_information"
    assert waiting.confirmation.missing_fields_json == ["text"]
    assert executor.calls == []
    confirmation_id = waiting.confirmation.id
    task_id = waiting.task.id

    resumed = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "商品是：316L 不锈钢保温杯，容量 500ml，品牌“北纬”，磨砂黑。",
        user_message_id="user-message-product-source",
    )
    saved = AgentState.model_validate(session.get(Task, task_id).input_json["agent_state"])
    confirmation = session.get(ConfirmationRequest, confirmation_id)

    assert resumed.task.id == task_id
    assert resumed.task.status == TaskStatus.COMPLETED
    assert session.scalar(select(func.count()).select_from(Task)) == 1
    assert saved.entities["text"].startswith("商品是：316L")
    assert saved.missing_fields == []
    assert confirmation.version == 2
    assert confirmation.missing_fields_json == []
    assert executor.calls == [("product_data_prepare", task_id, executor.calls[0][2])]
    extraction_request = gateway.requests[1]
    assert extraction_request.input_items[-1]["content"] == (
        '{"text":"商品是：316L 不锈钢保温杯，容量 500ml，品牌“北纬”，磨砂黑。",'
        '"required_fields":["text"]}'
    )
    session.close()


def test_legacy_semantic_confirmation_reply_is_migrated_and_resumes(tmp_path) -> None:
    """A pending confirmation created before normalization (carrying a free-form
    semantic label) must still accept a follow-up reply: the label is migrated to
    the Skill's real ``text`` field before field extraction."""
    session, conversation = build_session(tmp_path)
    skills = create_default_registry()
    gateway = FakeGateway(
        {
            "scenario": "manufacturing",
            "goal": "整理保温杯商品资料",
            "entities": {"category": "保温杯"},
            "missing_fields": ["需整理资料的商品名称"],
            "suggested_skill": "product_data_prepare",
        },
        {"text": "商品是：316L 不锈钢保温杯，容量 500ml，品牌“北纬”。"},
    )
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(
        session,
        gateway,
        executor,
        product_data_only_workflows(skills),
    )

    waiting = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "帮我整理一个商品的资料",
        model_mode=ModelMode.MANUAL_GLM,
        reasoning_effort="low",
    )
    task_id = waiting.task.id
    confirmation_id = waiting.confirmation.id
    # 模拟旧版本生成的确认卡：存的是语义标签而不是 Skill 真实入参字段。
    legacy = session.get(ConfirmationRequest, confirmation_id)
    legacy.missing_fields_json = ["需整理资料的商品名称"]
    session.commit()

    resumed = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "商品是：316L 不锈钢保温杯，容量 500ml，品牌“北纬”。",
        user_message_id="user-message-legacy-source",
    )
    saved = AgentState.model_validate(session.get(Task, task_id).input_json["agent_state"])
    confirmation = session.get(ConfirmationRequest, confirmation_id)

    assert resumed.task.id == task_id
    assert resumed.task.status == TaskStatus.COMPLETED
    assert saved.entities["text"].startswith("商品是：316L")
    assert saved.missing_fields == []
    assert confirmation.missing_fields_json == []
    assert executor.calls == [("product_data_prepare", task_id, executor.calls[0][2])]
    extraction_request = gateway.requests[1]
    assert extraction_request.input_items[-1]["content"] == (
        '{"text":"商品是：316L 不锈钢保温杯，容量 500ml，品牌“北纬”。",'
        '"required_fields":["text"]}'
    )
    session.close()


def test_invalid_extracted_field_type_keeps_information_confirmation_pending(tmp_path) -> None:
    """Merging a model-produced object into an integer field would corrupt downstream input."""
    session, conversation = build_session(tmp_path)
    skills, workflows = quantity_registries()
    gateway = FakeGateway(
        {
            "scenario": "sourcing",
            "goal": "采购保温杯",
            "entities": {"item": "保温杯"},
            "missing_fields": ["purchase_quantity"],
            "suggested_skill": "purchase_prepare",
        },
        {"purchase_quantity": {"unexpected": "object"}},
    )
    executor = FakeExecutor(skills)
    orchestrator = build_orchestrator(session, gateway, executor, workflows)
    waiting = orchestrator.handle_message(
        conversation.id,
        "pilot",
        "采购保温杯",
        ModelMode.MANUAL_GLM,
        "low",
    )
    task_id = waiting.task.id
    confirmation_id = waiting.confirmation.id

    corrected = orchestrator.handle_pending_turn(
        conversation.id,
        "pilot",
        "采购 500 件",
        user_message_id="user-message-invalid-quantity",
    )
    saved = AgentState.model_validate(session.get(Task, task_id).input_json["agent_state"])
    confirmation = session.get(ConfirmationRequest, confirmation_id)

    assert corrected.needs_clarification is True
    assert session.get(Task, task_id).status == TaskStatus.WAITING_CONFIRMATION
    assert saved.entities == {"item": "保温杯"}
    assert saved.missing_fields == ["purchase_quantity"]
    assert confirmation.status.value == "pending"
    assert confirmation.version == 1
    assert executor.calls == []
    session.close()

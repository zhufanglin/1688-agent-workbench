from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.domain.schemas import ModelRunResult, UsageBreakdown


class FakeGateway:
    """Deterministic dependency fake; this suite never calls Ark."""

    def __init__(self, *outputs: dict | str) -> None:
        self.outputs = list(outputs)
        self.requests = []

    def run(self, request):
        self.requests.append(request.model_copy(deep=True))
        output = self.outputs.pop(0)
        return ModelRunResult(
            response_id=f"fake-agent-api-{len(self.requests)}",
            model="gpt-5.6-luna",
            output_text=output if isinstance(output, str) else json.dumps(output, ensure_ascii=False),
            usage=UsageBreakdown(total_tokens=10),
            latency_ms=1,
            raw_status="completed",
        )


def build_client(tmp_path: Path, gateway: FakeGateway) -> TestClient:
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    return TestClient(create_app(settings, model_gateway_factory=lambda _: gateway))


def create_conversation(client: TestClient) -> str:
    response = client.post(
        "/api/conversations",
        json={"title": "新对话", "model_mode": "manual-glm"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def purchase_intent(*, missing_fields: list[str] | None = None) -> dict:
    return {
        "scenario": "sourcing",
        "goal": "整理保温杯采购清单",
        "entities": {"items": [{"name": "保温杯", "quantity": 500}]},
        "missing_fields": missing_fields or [],
        "suggested_skill": "purchase_list_prepare",
    }


def purchase_output() -> dict:
    return {
        "items": [{"name": "保温杯", "quantity": 500}],
        "quantity_summary": {"total": 500},
        "target_price": {"currency": "CNY", "amount": 20},
        "supplier_constraints": ["支持验厂"],
        "missing_fields": [],
    }


def product_data_output() -> dict:
    return {
        "product": {"name": "保温杯"},
        "attributes": {"material": "不锈钢"},
        "evidence": ["用户输入"],
        "missing_fields": [],
    }


def asset_plan_output() -> dict:
    def slots(prefix: str, count: int) -> list[dict]:
        return [
            {
                "slot_key": f"{prefix}-{index}",
                "purpose": f"{prefix} 素材 {index}",
                "source_strategy": "generate" if index == 1 else "reuse",
                "prompt_brief": f"保温杯 {prefix} 素材 {index}",
            }
            for index in range(1, count + 1)
        ]

    return {
        "main_images": slots("main", 6),
        "detail_images": slots("detail", 8),
        "sku_images": [],
    }


def safe_asset_plan(plan: dict) -> dict:
    return {
        category: [
            {
                "slot_key": slot["slot_key"],
                "category": category,
                "purpose": slot["purpose"],
                "source_strategy": slot["source_strategy"],
                "prompt_brief": slot["prompt_brief"],
            }
            for slot in plan[category]
        ]
        for category in ("main_images", "detail_images", "sku_images")
    }


def test_agent_message_returns_exact_contract_and_persists_structured_messages(
    tmp_path: Path,
) -> None:
    """Removing Agent API serialization or pre-orchestration persistence must fail here."""
    gateway = FakeGateway(purchase_intent(), purchase_output())
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)

        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "整理保温杯商品资料",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "user",
        "assistant",
        "task",
        "current_step",
        "confirmation",
        "actions",
    }
    assert body["task"]["status"] == "completed"
    assert body["current_step"] is None
    assert body["confirmation"] is None
    assert body["actions"] == []
    assert body["user"]["content"] == {"text": "整理保温杯商品资料"}
    content = body["assistant"]["content"]
    assert set(content) == {
        "type",
        "text",
        "task_id",
        "task_status",
        "step",
        "structured",
    }
    assert content["type"] == "result"
    assert content["task_id"] == body["task"]["id"]
    assert content["task_status"] == "completed"
    assert [item["role"] for item in history.json()["messages"]] == ["user", "assistant"]
    assert history.json()["messages"][0]["content"] == {"text": "整理保温杯商品资料"}
    assert history.json()["messages"][1]["content"] == content
    # 意图 + 业务步骤 + 完成态自然语言总结各一次模型请求
    assert len(gateway.requests) == 3


def test_agent_message_reports_missing_information_as_a_persisted_question(
    tmp_path: Path,
) -> None:
    """Dropping the pending-information card or its scope would hide required input."""
    gateway = FakeGateway(purchase_intent(missing_fields=["items"]))
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "帮我准备采购清单",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["task"]["status"] == "waiting_confirmation"
    assert body["current_step"]["status"] == "waiting_confirmation"
    assert body["confirmation"]["action_type"] == "provide_information"
    assert body["confirmation"]["missing_fields"] == ["items"]
    assert body["actions"] == [{
        "type": "provide_information",
        "confirmation_id": body["confirmation"]["id"],
        "missing_fields": ["items"],
    }]
    content = body["assistant"]["content"]
    assert content["type"] == "question"
    assert content["confirmation"] == body["confirmation"]
    assert len(gateway.requests) == 1


def test_agent_message_reports_gated_image_generation_without_calling_the_provider(
    tmp_path: Path,
) -> None:
    """A paid image action must surface a confirmation rather than invoke a client."""
    gateway = FakeGateway(
        {
            "scenario": "manufacturing",
            "goal": "规划保温杯素材",
            "entities": {},
            "missing_fields": [],
            "suggested_skill": "product_asset_plan",
        },
        product_data_output(),
        asset_plan_output(),
    )
    expected_plan = safe_asset_plan(asset_plan_output())
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "规划保温杯图片素材",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["task"]["status"] == "waiting_confirmation"
    assert body["current_step"]["skill_name"] == "product_image_generate"
    assert body["confirmation"]["action_type"] == "generate_paid_assets"
    assert body["assistant"]["content"]["type"] == "confirmation"
    assert body["task"]["state"]["asset_plan"] == expected_plan
    assert body["assistant"]["content"]["structured"]["asset_plan"] == expected_plan
    assert history.json()["messages"][-1]["content"]["structured"]["asset_plan"] == expected_plan
    assert body["actions"] == [
        {"type": "approve", "confirmation_id": body["confirmation"]["id"]},
        {"type": "reject", "confirmation_id": body["confirmation"]["id"]},
    ]
    assert len(gateway.requests) == 3


def test_agent_message_unknown_intent_persists_a_clarifying_question(
    tmp_path: Path,
) -> None:
    """A model-invented Skill must not turn an audit task into a user-visible result."""
    gateway = FakeGateway(
        {
            "scenario": "general",
            "goal": "执行未知动作",
            "entities": {},
            "missing_fields": [],
            "suggested_skill": "made_up_skill",
        }
    )
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "执行系统没有的动作",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["assistant"]["content"]["type"] == "question"
    assert body["assistant"]["content"]["structured"]["needs_clarification"] is True
    assert body["current_step"] is None
    assert body["confirmation"] is None
    # 意图解析 + 未命中后的自由对话兜底（测试网关无第二个输出，按设计降级固定引导文案）
    assert len(gateway.requests) == 2


def test_agent_endpoints_fail_closed_for_foreign_conversation_and_task(tmp_path: Path) -> None:
    """A 404 must not reveal or mutate a resource that belongs to another user."""
    from app.domain.enums import ModelMode, TaskStatus
    from app.domain.models import Conversation, Task, User

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        with client.app.state.session_factory() as session:
            session.add(User(id="other", display_name="Other user"))
            conversation = Conversation(
                user_id="other",
                title="Private conversation",
                active_model_mode=ModelMode.MANUAL_GLM,
            )
            task = Task(
                user_id="other",
                conversation_id=conversation.id,
                title="Private task",
                status=TaskStatus.QUEUED,
            )
            session.add_all([conversation, task])
            session.commit()
            conversation_id, task_id = conversation.id, task.id

        foreign_message = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "不应被保存",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        foreign_resume = client.post(f"/api/tasks/{task_id}/resume")

    assert foreign_message.status_code == 404
    assert foreign_resume.status_code == 404
    assert gateway.requests == []


def test_agent_resume_is_status_gated_and_uses_the_persisted_orchestrator_state(
    tmp_path: Path,
) -> None:
    """Bypassing the status gate could replay a waiting or completed Agent step."""
    from app.domain.enums import TaskStatus
    from app.domain.models import Task

    gateway = FakeGateway(purchase_intent(), purchase_output())
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        created = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "整理保温杯采购清单",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        task_id = created.json()["task"]["id"]

        for resumable_status in (
            TaskStatus.QUEUED,
            TaskStatus.NEEDS_ATTENTION,
            TaskStatus.INTERRUPTED,
        ):
            with client.app.state.session_factory() as session:
                task = session.get(Task, task_id)
                task.status = resumable_status
                session.commit()
            resumed = client.post(f"/api/tasks/{task_id}/resume")
            assert resumed.status_code == 200
            assert set(resumed.json()) == {
                "user",
                "assistant",
                "task",
                "current_step",
                "confirmation",
                "actions",
            }
            assert resumed.json()["user"] is None
            assert resumed.json()["assistant"]["content"]["task_id"] == task_id
            assert resumed.json()["task"]["status"] == "completed"

        with client.app.state.session_factory() as session:
            task = session.get(Task, task_id)
            task.status = TaskStatus.WAITING_CONFIRMATION
            session.commit()
        waiting = client.post(f"/api/tasks/{task_id}/resume")

    assert created.status_code == 200
    assert waiting.status_code == 409
    # 首次创建：意图 + 业务步骤 + 完成总结；后续对已完成任务的 resume 不重复生成总结
    assert gateway.requests and len(gateway.requests) == 3


def test_agent_message_validation_uses_the_standard_clear_4xx_envelope(tmp_path: Path) -> None:
    """An invalid Agent payload must fail before persistence or orchestration."""
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={"content": "", "model_mode": "manual-glm"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert gateway.requests == []


def test_taskless_vague_confirmation_turn_persists_assistant_and_unique_context(
    tmp_path: Path,
) -> None:
    """A vague reply must not leave history with an unanswered user message."""
    from datetime import timedelta

    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task, utc_now
    from app.services.confirmation_gate import ConfirmationGate

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                conversation_id=conversation_id,
                title="待提交采购",
                status=TaskStatus.WAITING_CONFIRMATION,
            )
            session.add(task)
            session.flush()
            confirmation = ConfirmationGate(session).request(
                task_id=task.id,
                user_id="pilot",
                action_type="submit_purchase",
                risk_level=RiskLevel.HIGH,
                summary="提交采购单",
                payload={"items": ["CUP-001"]},
                expires_at=utc_now() + timedelta(hours=1),
            )
            session.commit()
            task_id, confirmation_id = task.id, confirmation.id

        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "好的，继续看看",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["assistant"] is not None
    assert body["assistant"]["content"]["type"] == "question"
    assert body["task"]["id"] == task_id
    assert body["confirmation"]["id"] == confirmation_id
    assert body["assistant"]["content"]["confirmation"]["id"] == confirmation_id
    assert [item["role"] for item in history.json()["messages"]] == ["user", "assistant"]
    assert gateway.requests == []


def test_taskless_failed_information_extraction_persists_the_unique_context(
    tmp_path: Path,
) -> None:
    """A malformed extraction result still needs an assistant reply and retry context."""
    from datetime import timedelta

    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task, utc_now
    from app.services.confirmation_gate import ConfirmationGate

    gateway = FakeGateway("not-json")
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                conversation_id=conversation_id,
                title="补充采购数量",
                status=TaskStatus.WAITING_CONFIRMATION,
                input_json={},
            )
            session.add(task)
            session.flush()
            confirmation = ConfirmationGate(session).request(
                task_id=task.id,
                user_id="pilot",
                action_type="provide_information",
                risk_level=RiskLevel.LOW,
                summary="补充采购数量",
                payload={},
                missing_fields=["purchase_quantity"],
                expires_at=utc_now() + timedelta(hours=1),
            )
            session.commit()
            task_id, confirmation_id = task.id, confirmation.id

        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "采购 500 件",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["assistant"] is not None
    assert body["assistant"]["content"]["type"] == "question"
    assert body["task"]["id"] == task_id
    assert body["confirmation"]["id"] == confirmation_id
    assert body["actions"] == [{
        "type": "provide_information",
        "confirmation_id": confirmation_id,
        "missing_fields": ["purchase_quantity"],
    }]
    assert [item["role"] for item in history.json()["messages"]] == ["user", "assistant"]
    assert len(gateway.requests) == 1


def test_taskless_turn_with_multiple_pending_items_attaches_no_arbitrary_context(
    tmp_path: Path,
) -> None:
    """Ambiguous pending state must persist the reply without selecting one task."""
    from datetime import timedelta

    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task, utc_now
    from app.services.confirmation_gate import ConfirmationGate

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        with client.app.state.session_factory() as session:
            gate = ConfirmationGate(session)
            for title in ("第一项采购", "第二项采购"):
                task = Task(
                    user_id="pilot",
                    conversation_id=conversation_id,
                    title=title,
                    status=TaskStatus.WAITING_CONFIRMATION,
                )
                session.add(task)
                session.flush()
                gate.request(
                    task_id=task.id,
                    user_id="pilot",
                    action_type="submit_purchase",
                    risk_level=RiskLevel.HIGH,
                    summary=title,
                    payload={},
                    expires_at=utc_now() + timedelta(hours=1),
                )
            session.commit()

        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "确认执行",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["assistant"] is not None
    assert body["task"] is None
    assert body["confirmation"] is None
    assert body["actions"] == []
    assert body["assistant"]["content"]["task_id"] is None
    assert body["assistant"]["content"]["structured"]["asset_plan"] is None
    assert "confirmation" not in body["assistant"]["content"]
    assert gateway.requests == []


def test_agent_resume_projects_task_errors_without_raw_internal_details(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Provider secrets and hosts in durable audit data must never reach Agent clients."""
    from app.domain.agent_schemas import AgentTurnResult
    from app.domain.enums import TaskStatus
    from app.domain.models import Task

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                title="内部失败任务",
                status=TaskStatus.NEEDS_ATTENTION,
                error_json={
                    "code": "provider_failure",
                    "message": "token=fake-secret-123 at ark.internal.example",
                    "request": {"prompt": "private payload"},
                },
            )
            session.add(task)
            session.commit()
            task_id = task.id

        class FakeOrchestrator:
            def resume(self, _task_id, _user_id):
                with client.app.state.session_factory() as session:
                    current = session.get(Task, task_id)
                    return AgentTurnResult(
                        task=current,
                        message={"type": "error", "text": "任务需要处理后才能继续。"},
                    )

        monkeypatch.setattr(
            "app.api.agent.build_agent_orchestrator",
            lambda _request, _session: FakeOrchestrator(),
        )
        response = client.post(f"/api/tasks/{task_id}/resume")

    assert response.status_code == 200
    task_view = response.json()["task"]
    encoded = json.dumps(response.json(), ensure_ascii=False)
    assert task_view["error"] == {
        "code": "agent_needs_attention",
        "message": "任务需要处理后才能继续。",
    }
    for secret_fragment in (
        "fake-secret-123",
        "ark.internal.example",
        "private payload",
        "provider_failure",
    ):
        assert secret_fragment not in encoded


def test_taskless_image_confirmation_uses_resolved_task_for_every_state_field(
    tmp_path: Path,
) -> None:
    """A resolved confirmation task must not yield a contradictory empty status card."""
    from datetime import timedelta

    from app.domain.agent_schemas import AgentState, AgentStepState
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task, utc_now
    from app.services.confirmation_gate import ConfirmationGate

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                conversation_id=conversation_id,
                title="保温杯素材生成",
                skill_name="product_asset_workflow",
                status=TaskStatus.WAITING_CONFIRMATION,
            )
            session.add(task)
            session.flush()
            raw_plan = asset_plan_output()
            raw_plan["main_images"][0].update({
                "reference_file_ids": ["private-file-id"],
                "file_path": "C:/internal/private.png",
                "b64_json": "not-for-browser",
                "provider_response_id": "provider-secret-id",
                "diagnostics_url": "http://internal.assets.local/trace",
            })
            image_step = AgentStepState(
                step_key="generate-product-image",
                skill_name="product_image_generate",
                status="waiting_confirmation",
                input={"slot_key": "main-1", "prompt": "保温杯主图"},
                output={},
                idempotency_key=f"{task.id}:generate-product-image:v1",
            )
            state = AgentState(
                goal="规划保温杯素材",
                scenario="manufacturing",
                entities={"internal_note": "do-not-return"},
                missing_fields=[],
                workflow_key="product_asset_workflow",
                steps=[
                    AgentStepState(
                        step_key="plan-product-assets",
                        skill_name="product_asset_plan",
                        status="completed",
                        input={},
                        output=raw_plan,
                        idempotency_key=f"{task.id}:plan-product-assets:v1",
                    ),
                    image_step,
                ],
                next_step_index=1,
            )
            task.input_json = {"agent_state": state.model_dump(mode="json")}
            confirmation = ConfirmationGate(session).request(
                task_id=task.id,
                user_id="pilot",
                action_type="generate_paid_assets",
                risk_level=RiskLevel.MEDIUM,
                summary="生成保温杯主图",
                payload={
                    "step_key": image_step.step_key,
                    "idempotency_key": image_step.idempotency_key,
                    "slot_idempotency_key": f"{image_step.idempotency_key}:main-1",
                    "input": {
                        "task_id": task.id,
                        "slot_key": "main-1",
                        "prompt": "保温杯主图",
                        "reference_file_ids": ["confirmation-private-file-id"],
                        "b64_json": "confirmation-not-for-browser",
                    },
                    "provider_response_id": "confirmation-provider-secret-id",
                    "diagnostics_url": "http://confirmation.internal/trace",
                },
                expires_at=utc_now() + timedelta(hours=1),
            )
            session.commit()
            confirmation_id = confirmation.id

        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "我再考虑一下",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    body = response.json()
    expected_step = {
        "step_key": "generate-product-image",
        "skill_name": "product_image_generate",
        "status": "waiting_confirmation",
    }
    assert body["confirmation"]["id"] == confirmation_id
    assert set(body["confirmation"]) == {
        "id",
        "action_type",
        "risk_level",
        "summary",
        "status",
        "version",
        "missing_fields",
        "expires_at",
    }
    assert body["current_step"] == expected_step
    assert body["task"]["workflow_key"] == "product_asset_workflow"
    assert body["task"]["state"]["workflow_key"] == "product_asset_workflow"
    assert body["task"]["state"]["current_step"] == expected_step
    expected_plan = safe_asset_plan(raw_plan)
    assert body["task"]["state"]["asset_plan"] == expected_plan
    content = body["assistant"]["content"]
    assert content["step"] == expected_step
    assert content["structured"]["workflow_key"] == "product_asset_workflow"
    assert content["structured"]["agent_state"]["workflow_key"] == "product_asset_workflow"
    assert content["structured"]["agent_state"]["current_step"] == expected_step
    assert content["structured"]["asset_plan"] == expected_plan
    assert content["structured"]["agent_state"]["asset_plan"] == expected_plan
    assert history.json()["messages"][-1]["content"] == content
    encoded = json.dumps({"response": body, "history": history.json()}, ensure_ascii=False)
    for forbidden in (
        "private-file-id",
        "C:/internal/private.png",
        "not-for-browser",
        "provider-secret-id",
        "internal.assets.local",
        "reference_file_ids",
        "file_path",
        "b64_json",
        "provider_response_id",
        "diagnostics_url",
        "confirmation-private-file-id",
        "confirmation-not-for-browser",
        "confirmation-provider-secret-id",
        "confirmation.internal",
        "slot_idempotency_key",
        "idempotency_key",
    ):
        assert forbidden not in encoded


def test_failed_information_extraction_never_leaks_raw_task_blobs_or_diagnostics(
    tmp_path: Path,
) -> None:
    """The Agent allow-list must exclude validation artifacts from response and history."""
    from datetime import timedelta

    from app.domain.agent_schemas import AgentState, AgentStepState
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task, utc_now
    from app.services.confirmation_gate import ConfirmationGate

    fake_secret = "super-secret-input-value"
    internal_host = "http://ark.internal.example/diagnostics"
    provider_detail = "provider detail not for browser"
    gateway = FakeGateway({"purchase_quantity": fake_secret})
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                conversation_id=conversation_id,
                title="补充采购数量",
                skill_name="purchase_list_workflow",
                status=TaskStatus.WAITING_CONFIRMATION,
            )
            session.add(task)
            session.flush()
            state = AgentState(
                goal="采购保温杯",
                scenario="sourcing",
                entities={"diagnostic_url": internal_host},
                missing_fields=["purchase_quantity"],
                workflow_key="purchase_list_workflow",
                steps=[
                    AgentStepState(
                        step_key="prepare-purchase-list",
                        skill_name="purchase_list_prepare",
                        status="waiting_confirmation",
                        input={"input_value": fake_secret},
                        output={},
                        idempotency_key=f"{task.id}:prepare-purchase-list:v1",
                    )
                ],
                next_step_index=0,
            )
            task.input_json = {
                "agent_state": state.model_dump(mode="json"),
                "diagnostics": {
                    "url": internal_host,
                    "provider_detail": provider_detail,
                    "raw_exception": f"invalid input_value={fake_secret}",
                },
            }
            confirmation = ConfirmationGate(session).request(
                task_id=task.id,
                user_id="pilot",
                action_type="provide_information",
                risk_level=RiskLevel.LOW,
                summary="补充采购数量",
                payload={},
                missing_fields=["purchase_quantity"],
                expires_at=utc_now() + timedelta(hours=1),
            )
            session.commit()

        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "采购数量保密",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert response.status_code == 200
    assert set(response.json()["task"]) == {
        "id",
        "conversation_id",
        "title",
        "status",
        "workflow_key",
        "state",
        "created_at",
        "updated_at",
        "error",
    }
    encoded_response = json.dumps(response.json(), ensure_ascii=False)
    encoded_history = json.dumps(history.json(), ensure_ascii=False)
    for forbidden in (
        fake_secret,
        internal_host,
        provider_detail,
        "input_value",
        "diagnostics",
        "raw_exception",
        "ValidationError",
    ):
        assert forbidden not in encoded_response
        assert forbidden not in encoded_history


# ---------------------------------------------------------------------------
# 模型主导增强行为：闲聊直答、完成总结、多轮上下文注入
# ---------------------------------------------------------------------------


def chat_intent() -> dict:
    return {
        "scenario": "general",
        "goal": "用户在打招呼",
        "entities": {},
        "missing_fields": [],
        "suggested_skill": None,
    }


def product_data_intent() -> dict:
    return {
        "scenario": "manufacturing",
        "goal": "整理保温杯的商品资料",
        "entities": {},
        "missing_fields": [],
        "suggested_skill": "product_data_workflow",
    }


def test_greeting_without_workflow_gets_conversational_model_reply(tmp_path):
    """纯闲聊（suggested_skill=None）由模型自然回复并以 question 消息持久化。"""
    reply = "你好呀！我是你的 1688 电商小助手，可以帮你整理商品资料、比较供应商、编制采购清单或做店铺诊断，今天想先处理哪一件？"
    gateway = FakeGateway(chat_intent(), reply)
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={"content": "你好", "model_mode": "manual-glm", "reasoning_effort": "low"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["assistant"]["content"]["type"] == "question"
    assert body["assistant"]["content"]["structured"]["needs_clarification"] is True
    assert reply in json.dumps(body, ensure_ascii=False)

    assert len(gateway.requests) == 2
    intent_payload = json.loads(gateway.requests[0].input_items[1]["content"])
    assert intent_payload["text"] == "你好"
    # 对话无历史时，意图请求不带 history/previous_summary 内容
    assert intent_payload.get("history") is None
    assert intent_payload.get("previous_summary") is None
    # 兜底请求：人格 system + 当前消息，且使用该轮的 model_mode
    system_text = gateway.requests[1].input_items[0]["content"]
    assert "1688" in system_text and "输出 JSON" in system_text
    assert gateway.requests[1].input_items[-1] == {
        "role": "user",
        "content": "你好",
    }


def test_business_completion_returns_natural_language_summary(tmp_path):
    """业务完成后由模型把结构化结果总结成口语化消息，替代固定文案。"""
    summary = "已整理好保温杯的商品资料：材质不锈钢，部分规格还待补充，需要我继续吗？"
    gateway = FakeGateway(product_data_intent(), product_data_output(), summary)
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={"content": "整理保温杯的商品资料", "model_mode": "manual-glm"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["task"]["status"] == "completed"
    assert body["task"]["workflow_key"] == "product_data_workflow"
    assert body["assistant"]["content"]["text"] == summary
    assert "任务已完成" not in json.dumps(body, ensure_ascii=False)
    # 意图 + 业务步骤 + 完成总结
    assert len(gateway.requests) == 3
    summary_system = gateway.requests[2].input_items[0]["content"]
    assert "口语" in summary_system and "编造" in summary_system


def test_business_completion_summary_degrades_to_fixed_text_on_model_failure(tmp_path):
    """总结模型调用失败时回退到原固定文案，任务仍正常进入终态。"""
    gateway = FakeGateway(product_data_intent(), product_data_output())
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        response = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={"content": "整理保温杯的商品资料", "model_mode": "manual-glm"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["task"]["status"] == "completed"
    # 无额外输出的 FakeGateway 会让总结调用抛异常，按设计降级
    assert "任务已完成" in json.dumps(body, ensure_ascii=False)
    assert len(gateway.requests) == 3


def test_followup_uses_history_and_previous_workflow_summary(tmp_path):
    """业务完成后的下一轮请求会携带最近对话与上一轮产出摘要。"""
    first_summary = "已整理好保温杯的商品资料，规格已列出，还需要我做什么？"
    gateway = FakeGateway(
        # 第一轮：商品资料工作流（意图 + 业务输出 + 完成总结）
        product_data_intent(),
        product_data_output(),
        first_summary,
        # 第二轮：纯闲聊
        chat_intent(),
        "好的，随时可以继续帮你。",
    )
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        first = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={"content": "整理保温杯的商品资料", "model_mode": "manual-glm"},
        )
        assert first.status_code == 200
        assert first.json()["task"]["status"] == "completed"
        second = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={"content": "好的，谢谢你", "model_mode": "manual-glm"},
        )
        history = client.get(f"/api/conversations/{conversation_id}")

    assert second.status_code == 200
    assert second.json()["assistant"]["content"]["type"] == "question"
    assert "随时可以继续帮你" in json.dumps(second.json(), ensure_ascii=False)

    assert len(gateway.requests) == 5
    # 第二轮意图请求（下标 3）携带历史与上一轮产出摘要
    followup_intent_payload = json.loads(gateway.requests[3].input_items[1]["content"])
    assert followup_intent_payload["text"] == "好的，谢谢你"
    assert any(
        item == {"role": "user", "content": "整理保温杯的商品资料"}
        for item in followup_intent_payload["history"]
    )
    assert "保温杯" in followup_intent_payload["previous_summary"]
    # 第一轮完成总结（下标 2）已落库进对话历史，第二轮可读到
    assert first_summary in json.dumps(history.json(), ensure_ascii=False)


def test_consecutive_business_rounds_with_history_keep_intent_evidence_valid(tmp_path):
    """完成首轮业务后立即再发一轮路由到工作流的消息（携带历史与产出摘要）时，
    被绑定为工作流第一步证据的 intent SkillRun 输入含 history/previous_summary，
    与 step.input 不一致会造成“已完成的步骤没有匹配 SkillRun”的无效状态失败。
    """
    gateway = FakeGateway(
        # 第一轮：商品资料工作流（意图 + 业务输出 + 完成总结）
        product_data_intent(),
        product_data_output(),
        "第一轮资料整理完成，还需要我做什么？",
        # 第二轮：仍路由到商品资料工作流（意图输入携带历史与上一轮产出摘要）
        product_data_intent(),
        product_data_output(),
        "第二轮资料整理完成。",
    )
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        responses = []
        for content in ("整理保温杯商品资料", "把刚才的资料再整理一份发给运营"):
            response = client.post(
                f"/api/conversations/{conversation_id}/agent/messages",
                json={"content": content, "model_mode": "manual-glm", "reasoning_effort": "low"},
            )
            assert response.status_code == 200
            responses.append(response.json())

    assert [body["task"]["status"] for body in responses] == ["completed", "completed"]
    assert [body["task"]["error"] for body in responses] == [None, None]
    # 第二轮意图请求（下标 3）确实携带了多轮上下文，复现修复前的触发条件
    followup_intent_payload = json.loads(gateway.requests[3].input_items[1]["content"])
    assert any(
        item == {"role": "user", "content": "整理保温杯商品资料"}
        for item in followup_intent_payload["history"]
    )
    assert "保温杯" in followup_intent_payload["previous_summary"]


# ---------------------------------------------------------------------------
# 执行进度查询与结果导出
# ---------------------------------------------------------------------------


def test_agent_work_status_observes_running_tasks(tmp_path: Path) -> None:
    """进度轮询端点在任务运行期间返回可安全投影的任务步骤状态。"""
    from app.domain.enums import TaskStatus
    from app.domain.models import Task

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        idle = client.get(f"/api/conversations/{conversation_id}/agent/status")
        assert idle.status_code == 200
        assert idle.json() == {"running": False, "task": None}

        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                conversation_id=conversation_id,
                title="保温杯商品资料整理",
                status=TaskStatus.QUEUED,
            )
            session.add(task)
            session.commit()
            task_id = task.id

        queued = client.get(f"/api/conversations/{conversation_id}/agent/status")
        assert queued.status_code == 200
        body = queued.json()
        assert body["running"] is True
        assert body["task"]["id"] == task_id
        assert body["task"]["title"] == "保温杯商品资料整理"
        assert body["task"]["status"] == "queued"
        assert body["task"]["error"] is None
        assert set(body["task"]) == {
            "id",
            "conversation_id",
            "title",
            "status",
            "workflow_key",
            "state",
            "created_at",
            "updated_at",
            "error",
        }

        with client.app.state.session_factory() as session:
            current = session.get(Task, task_id)
            current.status = TaskStatus.RUNNING
            session.commit()

        running = client.get(f"/api/conversations/{conversation_id}/agent/status")
        assert running.json()["running"] is True
        assert running.json()["task"]["status"] == "running"


def test_agent_export_downloads_finished_result_as_md_csv_json(tmp_path: Path) -> None:
    """结果导出接口只能导出已完成任务，三种格式均可下载且不泄漏内部步骤输入。"""
    summary = "已整理好保温杯的商品资料：材质不锈钢 316，支持 500 个起订。"
    gateway = FakeGateway(
        product_data_intent(),
        product_data_output(),
        summary,
    )
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        created = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "整理保温杯的商品资料",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        assert created.status_code == 200
        assert created.json()["task"]["status"] == "completed"
        task_id = created.json()["task"]["id"]
        after = client.get(f"/api/conversations/{conversation_id}/agent/status")
        assert after.json()["running"] is False

        for fmt, content_type, marker in (
            ("md", "text/markdown", summary),
            ("markdown", "text/markdown", summary),
            ("json", "application/json", summary),
            ("csv", "text/csv", "不锈钢"),
        ):
            response = client.get(
                f"/api/conversations/{conversation_id}/agent/tasks/{task_id}/export",
                params={"format": fmt},
            )
            assert response.status_code == 200, fmt
            assert response.headers["content-type"].startswith(content_type)
            assert "attachment" in response.headers["content-disposition"]
            decoded = response.content.decode("utf-8")
            assert marker in decoded
            # 导出中只包含执行步骤的产出数据，不包含步骤原始输入
            assert "input_value" not in decoded

        bad = client.get(
            f"/api/conversations/{conversation_id}/agent/tasks/{task_id}/export",
            params={"format": "docx"},
        )
        assert bad.status_code == 422

    # 意图 + 业务步骤 + 完成总结
    assert len(gateway.requests) == 3


def test_agent_export_fails_before_completion(tmp_path: Path) -> None:
    """未完成的任务导出应返回 409，避免把半成品当作最终交付。"""
    from app.domain.enums import TaskStatus
    from app.domain.models import Task

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = create_conversation(client)
        with client.app.state.session_factory() as session:
            task = Task(
                user_id="pilot",
                conversation_id=conversation_id,
                title="整理进行中",
                status=TaskStatus.RUNNING,
            )
            session.add(task)
            session.commit()
            task_id = task.id

        response = client.get(
            f"/api/conversations/{conversation_id}/agent/tasks/{task_id}/export",
            params={"format": "md"},
        )

    assert response.status_code == 409


def test_agent_export_fails_closed_for_foreign_conversation_task(tmp_path: Path) -> None:
    """导出接口必须与其它 Agent 端点一致对非本人资源返回 404。"""
    from app.domain.enums import ModelMode, TaskStatus
    from app.domain.models import Conversation, Task, User

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        with client.app.state.session_factory() as session:
            session.add(User(id="other", display_name="Other user"))
            conversation = Conversation(
                user_id="other",
                title="Private conversation",
                active_model_mode=ModelMode.MANUAL_GLM,
            )
            task = Task(
                user_id="other",
                conversation_id=conversation.id,
                title="Private task",
                status=TaskStatus.COMPLETED,
            )
            session.add_all([conversation, task])
            session.commit()
            conversation_id, task_id = conversation.id, task.id

        status = client.get(f"/api/conversations/{conversation_id}/agent/status")
        export = client.get(
            f"/api/conversations/{conversation_id}/agent/tasks/{task_id}/export",
            params={"format": "json"},
        )

    assert status.status_code == 404
    assert export.status_code == 404

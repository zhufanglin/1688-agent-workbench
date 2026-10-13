from __future__ import annotations

from pathlib import Path
from datetime import timedelta
import json

from fastapi.testclient import TestClient

from app.domain.schemas import ModelRunResult, UsageBreakdown


class FakeGateway:
    def __init__(self) -> None:
        self.requests = []

    def run(self, request):
        self.requests.append(request.model_copy(deep=True))
        return ModelRunResult(
            response_id=f"resp_{len(self.requests)}",
            model={"manual-glm": "glm-5-3-flash-260828"}[request.model_mode.value],
            output_text=f"回答 {len(self.requests)}",
            usage=UsageBreakdown(total_tokens=12),
            latency_ms=25,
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
    app = create_app(settings, model_gateway_factory=lambda _: gateway)
    return TestClient(app)


def test_message_api_persists_user_and_assistant_messages(tmp_path: Path) -> None:
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        created = client.post(
            "/api/conversations",
            json={"title": "采购助手", "model_mode": "manual-glm"},
        )
        assert created.status_code == 201
        conversation_id = created.json()["id"]

        sent = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "content": "帮我整理采购需求",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        detail = client.get(f"/api/conversations/{conversation_id}")

    assert sent.status_code == 200
    assert sent.json()["assistant"]["content"]["text"] == "回答 1"
    assert [item["role"] for item in detail.json()["messages"]] == ["user", "assistant"]
    assert gateway.requests[0].input_items == [
        {"role": "user", "content": "帮我整理采购需求"}
    ]


def test_compare_rejects_repeated_or_preview_modes(tmp_path: Path) -> None:
    """比较端点要 2-3 个**互不相同的手动档**。

    ★ 豆包三档拔掉后枚举里只剩 manual-glm 一个手动档，所以"两个不同模型对比"
      这条请求今天**构造不出来** —— 这里守住它必须 422，且绝不能偷偷发起付费调用。
      若哪天要恢复多档对比，得先加回枚举值（并同步 model_gateway 的映射）。
    """
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = client.post(
            "/api/conversations",
            json={"title": "供应商比较", "model_mode": "manual-glm"},
        ).json()["id"]
        repeated = client.post(
            f"/api/conversations/{conversation_id}/compare",
            json={
                "model_modes": ["manual-glm", "manual-glm"],
                "reasoning_effort": "low",
                "message": "比较三家供应商",
            },
        )
        preview = client.post(
            f"/api/conversations/{conversation_id}/compare",
            json={
                "model_modes": ["manual-glm", "auto-preview"],
                "reasoning_effort": "low",
                "message": "比较三家供应商",
            },
        )

    assert repeated.status_code == 422
    assert preview.status_code == 422
    assert gateway.requests == []


def test_model_catalog_exposes_manual_capabilities_without_paid_call(tmp_path: Path) -> None:
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        response = client.get("/api/models")

    assert response.status_code == 200
    assert response.json() == {
        "models": [
            {
                "mode": "manual-glm",
                "model": "glm-5-3-flash-260828",
                "reasoning_efforts": ["low", "high"],
                "availability": "unchecked",
            },
        ],
        "auto_preview": {"executes_model": False},
    }
    assert gateway.requests == []


def test_retry_creates_a_new_task_run_and_preserves_failed_run(tmp_path: Path) -> None:
    from app.domain.enums import RunStatus
    from app.repositories.tasks import TaskRepository

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        with client.app.state.session_factory() as session:
            repository = TaskRepository(session)
            task = repository.create(
                user_id="pilot",
                title="商品资料整理",
                skill_name="product_data_prepare",
                input_data={"sku": "CUP-001"},
            )
            failed_run = repository.start_run(task.id)
            repository.finish_run(
                failed_run.id,
                RunStatus.FAILED,
                error={"code": "temporary_failure"},
            )
            session.commit()
            task_id = task.id

        retried = client.post(f"/api/tasks/{task_id}/retry")
        detail = client.get(f"/api/tasks/{task_id}")

    assert retried.status_code == 200
    assert retried.json()["attempt"] == 2
    assert [item["status"] for item in detail.json()["runs"]] == ["failed", "running"]
    assert detail.json()["error"] == {"code": "temporary_failure"}


def test_unsupported_model_mode_uses_standard_error_envelope(tmp_path: Path) -> None:
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        response = client.post(
            "/api/conversations",
            json={"title": "错误模型", "model_mode": "gpt-4"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_model_mode"
    assert response.json()["error"]["retryable"] is False
    assert gateway.requests == []


def test_explicit_skill_message_returns_structured_task_result(tmp_path: Path) -> None:
    gateway = FakeGateway()
    intent_output = {
        "scenario": "sourcing",
        "goal": "比较供应商",
        "entities": {"category": "保温杯"},
        "missing_fields": ["采购量"],
        "suggested_skill": "supplier_compare",
    }

    def run_skill(request):
        gateway.requests.append(request.model_copy(deep=True))
        return ModelRunResult(
            response_id="resp_skill_api",
            model="gpt-5.6-luna",
            output_text=json.dumps(intent_output, ensure_ascii=False),
            usage=UsageBreakdown(total_tokens=48),
            latency_ms=20,
            raw_status="completed",
        )

    gateway.run = run_skill
    with build_client(tmp_path, gateway) as client:
        conversation_id = client.post(
            "/api/conversations",
            json={"title": "Skill 会话", "model_mode": "manual-glm"},
        ).json()["id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "content": "帮我比较保温杯供应商",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
                "skill_name": "intent_extract",
                "skill_payload": {"text": "帮我比较保温杯供应商"},
            },
        )

    assert response.status_code == 200
    content = response.json()["assistant"]["content"]
    assert content["structured"] == intent_output
    assert isinstance(content["task_id"], str) and len(content["task_id"]) == 36
    assert content["skill_name"] == "intent_extract"


def test_history_list_is_user_scoped_and_contains_summary(tmp_path: Path) -> None:
    from app.domain.enums import ConfirmationStatus, MessageRole, RiskLevel, TaskStatus
    from app.domain.models import ConfirmationRequest, Conversation, User, utc_now
    from app.repositories.conversations import ConversationRepository
    from app.repositories.tasks import TaskRepository

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = client.post(
            "/api/conversations",
            json={"title": "供应商比较", "model_mode": "manual-glm"},
        ).json()["id"]
        with client.app.state.session_factory() as session:
            session.add(User(id="other-user", display_name="其他用户"))
            session.add(
                Conversation(
                    user_id="other-user",
                    title="不应显示的会话",
                    active_model_mode="manual-glm",
                )
            )
            repository = ConversationRepository(session)
            repository.append_message(
                conversation_id,
                MessageRole.USER,
                {"text": "帮我比较三家供应商"},
            )
            task = TaskRepository(session).create(
                user_id="pilot",
                title="比较供应商",
                skill_name="supplier_compare",
                conversation_id=conversation_id,
            )
            task.status = TaskStatus.WAITING_CONFIRMATION
            session.add(
                ConfirmationRequest(
                    task_id=task.id,
                    action_type="contact_supplier",
                    risk_level=RiskLevel.HIGH,
                    summary="联系供应商前需要确认",
                    payload_json={},
                    status=ConfirmationStatus.PENDING,
                    expires_at=utc_now() + timedelta(days=1),
                    missing_fields_json=[],
                )
            )
            session.commit()

        response = client.get("/api/conversations")

    assert response.status_code == 200
    assert [item["user_id"] for item in response.json()] == ["pilot"]
    summary = response.json()[0]
    assert summary["last_message_preview"] == "帮我比较三家供应商"
    assert summary["message_count"] == 1
    assert summary["pending_confirmation_count"] == 1
    assert summary["latest_task_status"] == "waiting_confirmation"


def test_foreign_conversation_cannot_be_read_or_changed(tmp_path: Path) -> None:
    from app.domain.models import Conversation, User

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        with client.app.state.session_factory() as session:
            session.add(User(id="other-user", display_name="其他用户"))
            foreign = Conversation(
                user_id="other-user",
                title="其他用户的会话",
                active_model_mode="manual-glm",
            )
            session.add(foreign)
            session.commit()
            foreign_id = foreign.id

        detail = client.get(f"/api/conversations/{foreign_id}")
        message = client.post(
            f"/api/conversations/{foreign_id}/messages",
            json={
                "content": "不应写入",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        compare = client.post(
            f"/api/conversations/{foreign_id}/compare",
            json={
                "model_modes": ["manual-glm", "manual-glm"],
                "reasoning_effort": "low",
                "message": "不应比较",
            },
        )

    assert detail.status_code == 404
    assert message.status_code == 404
    # ★ 比较端点先做「模式必须互不相同」的入参校验，才查会话归属；
    #   三档豆包拔掉后只剩 manual-glm 一个手动档，构造不出合法的对比请求，
    #   所以这里拿到的是 422（入参校验）而不是 404。真正要保证的是
    #   **一个付费调用都没发**（下一行的断言）。
    assert compare.status_code == 422
    assert gateway.requests == []


def test_first_message_names_conversation_and_moves_it_to_top(tmp_path: Path) -> None:
    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        first_id = client.post(
            "/api/conversations",
            json={"title": "新对话", "model_mode": "manual-glm"},
        ).json()["id"]
        second_id = client.post(
            "/api/conversations",
            json={"title": "已有标题", "model_mode": "manual-glm"},
        ).json()["id"]

        sent = client.post(
            f"/api/conversations/{first_id}/messages",
            json={
                "content": "  帮我整理\n保温杯商品资料并生成上架字段  ",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        history = client.get("/api/conversations")

    assert sent.status_code == 200
    assert history.status_code == 200
    assert [item["id"] for item in history.json()[:2]] == [first_id, second_id]
    assert history.json()[0]["title"] == "帮我整理 保温杯商品资料并生成上架字段"


def test_delete_conversation_removes_its_messages_tasks_and_runs(tmp_path: Path) -> None:
    from sqlalchemy import func, select

    from app.domain.enums import ConfirmationStatus, RiskLevel
    from app.domain.models import ConfirmationRequest, Message, Task, TaskRun, utc_now
    from app.repositories.tasks import TaskRepository

    gateway = FakeGateway()
    with build_client(tmp_path, gateway) as client:
        conversation_id = client.post(
            "/api/conversations",
            json={"title": "待删除会话", "model_mode": "manual-glm"},
        ).json()["id"]
        client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "content": "这条对话稍后删除",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        with client.app.state.session_factory() as session:
            repository = TaskRepository(session)
            task = repository.create(
                user_id="pilot",
                title="关联任务",
                skill_name="product_data_prepare",
                conversation_id=conversation_id,
            )
            repository.start_run(task.id)
            session.add(
                ConfirmationRequest(
                    task_id=task.id,
                    action_type="publish_listing",
                    risk_level=RiskLevel.MEDIUM,
                    summary="确认发布",
                    payload_json={},
                    status=ConfirmationStatus.PENDING,
                    expires_at=utc_now() + timedelta(days=1),
                )
            )
            session.commit()

        deleted = client.delete(f"/api/conversations/{conversation_id}")
        detail = client.get(f"/api/conversations/{conversation_id}")
        history = client.get("/api/conversations")

        with client.app.state.session_factory() as session:
            rows = {
                model.__tablename__: session.scalar(select(func.count()).select_from(model))
                for model in (Message, Task, TaskRun, ConfirmationRequest)
            }

    assert deleted.status_code == 204
    assert detail.status_code == 404
    assert history.json() == []
    assert rows == {"messages": 0, "tasks": 0, "task_runs": 0, "confirmation_requests": 0}

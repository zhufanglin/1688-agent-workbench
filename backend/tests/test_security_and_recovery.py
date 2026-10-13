from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.domain.schemas import ModelRunResult, UsageBreakdown


class RecoveryGateway:
    """Fake only the external model boundary; persistence stays production-real."""

    def __init__(self) -> None:
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        return ModelRunResult(
            response_id="recovery-listing-response",
            model="gpt-5.6-terra",
            output_text=json.dumps(
                {
                    "title": "316 不锈钢保温杯",
                    "selling_points": ["耐用"],
                    "description_sections": [{"title": "材质", "body": "316 不锈钢"}],
                    "compliance_warnings": [],
                },
                ensure_ascii=False,
            ),
            usage=UsageBreakdown(input_tokens=10, output_tokens=20, total_tokens=30),
            latency_ms=1,
            raw_status="completed",
        )


class NoCallImages:
    def __init__(self) -> None:
        self.requests = []

    def generate(self, **kwargs):
        self.requests.append(kwargs)
        raise AssertionError("startup recovery must not call the image provider")


def secure_settings(tmp_path: Path):
    from app.config import Settings

    return Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="internal-secret-token",
        safety_hash_secret="safety-secret-value",
        session_required=True,
    )


def test_protected_endpoint_requires_session_and_login_cookie_is_strict(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(secure_settings(tmp_path), model_gateway_factory=lambda _: None)
    with TestClient(app) as client:
        health = client.get("/api/health")
        anonymous = client.get("/api/tasks")
        invalid = client.post("/api/session", json={"access_token": "wrong-token"})
        login = client.post("/api/session", json={"access_token": "internal-secret-token"})
        current = client.get("/api/session")

    assert health.status_code == 200
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "session_required"
    assert invalid.status_code == 401
    assert "internal-secret-token" not in invalid.text
    assert login.status_code == 200
    cookie = login.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/" in cookie
    assert current.json()["user"]["id"] == "pilot"


def test_browser_login_redirects_to_client_with_strict_session_cookie(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(secure_settings(tmp_path), model_gateway_factory=lambda _: None)
    with TestClient(app) as client:
        response = client.post(
            "/api/session/browser-login",
            data={"access_token": "internal-secret-token"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/#/dashboard"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie


def test_browser_login_rejects_wrong_token_without_echoing_it(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(secure_settings(tmp_path), model_gateway_factory=lambda _: None)
    with TestClient(app) as client:
        response = client.post(
            "/api/session/browser-login",
            data={"access_token": "wrong-browser-token"},
            follow_redirects=False,
        )

    assert response.status_code == 401
    assert "访问口令无效" in response.text
    assert "wrong-browser-token" not in response.text
    assert "set-cookie" not in response.headers


def test_safety_identifier_is_stable_and_does_not_reveal_user_id(tmp_path: Path) -> None:
    from app.services.session_service import safety_identifier

    settings = secure_settings(tmp_path)
    first = safety_identifier(settings, "pilot@example.com")
    second = safety_identifier(settings, "pilot@example.com")
    different = safety_identifier(settings, "other@example.com")

    assert first == second
    assert first != different
    assert "pilot" not in first
    assert len(first) == 64


def test_startup_recovery_interrupts_runs_expires_confirmations_and_cleans_old_parts(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.enums import ConfirmationStatus, RiskLevel, RunStatus, TaskStatus
    from app.domain.models import AuditLog, Base, ConfirmationRequest, Task, TaskRun, User
    from app.services.recovery import recover_interrupted_work

    settings = secure_settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        task = Task(user_id="pilot", title="未完成任务", status=TaskStatus.RUNNING)
        session.add(task)
        session.flush()
        run = TaskRun(task_id=task.id, attempt=1, status=RunStatus.RUNNING)
        session.add(run)
        confirmation = ConfirmationRequest(
            task_id=task.id,
            action_type="external_publish",
            risk_level=RiskLevel.HIGH,
            summary="发布商品",
            payload_json={},
            status=ConfirmationStatus.PENDING,
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        session.add(confirmation)
        session.commit()
        run_id, task_id, confirmation_id = run.id, task.id, confirmation.id

    temp_dir = settings.storage_dir / "tmp"
    temp_dir.mkdir(parents=True)
    stale = temp_dir / "stale.part"
    fresh = temp_dir / "fresh.part"
    stale.write_bytes(b"old")
    fresh.write_bytes(b"new")
    old_time = (datetime.now(timezone.utc) - timedelta(hours=25)).timestamp()
    import os
    os.utime(stale, (old_time, old_time))

    with session_factory() as session:
        result = recover_interrupted_work(settings, session)
        session.commit()
        assert session.get(TaskRun, run_id).status == RunStatus.INTERRUPTED
        assert session.get(Task, task_id).status == TaskStatus.NEEDS_ATTENTION
        assert session.get(ConfirmationRequest, confirmation_id).status == ConfirmationStatus.EXPIRED
        decisions = session.query(AuditLog).order_by(AuditLog.action).all()
        assert [(item.actor_id, item.action, item.target_type) for item in decisions] == [
            ("system:recovery", "recovery.confirmation_expired", "confirmation"),
            ("system:recovery", "recovery.legacy_interrupted", "task"),
        ]

    assert result["interrupted_runs"] == 1
    assert result["recovery_decisions"] == 2
    assert not stale.exists()
    assert fresh.exists()


def test_session_logout_removes_access(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(secure_settings(tmp_path), model_gateway_factory=lambda _: None)
    with TestClient(app) as client:
        client.post("/api/session", json={"access_token": "internal-secret-token"})
        assert client.get("/api/tasks").status_code == 200
        logout = client.delete("/api/session")
        protected = client.get("/api/tasks")

    assert logout.status_code == 204
    assert protected.status_code == 401


def test_tasks_are_visible_and_retryable_only_by_their_owner(tmp_path: Path) -> None:
    from app.domain.enums import TaskStatus
    from app.domain.models import Task, User
    from app.main import create_app
    from app.services.session_service import COOKIE_NAME, create_session_cookie

    settings = secure_settings(tmp_path)
    app = create_app(settings, model_gateway_factory=lambda _: None)
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            session.add(User(id="other", display_name="另一位用户"))
            owned = Task(user_id="other", title="我的任务", status=TaskStatus.FAILED)
            foreign = Task(user_id="pilot", title="他人的任务", status=TaskStatus.FAILED)
            session.add_all([owned, foreign])
            session.commit()
            owned_id, foreign_id = owned.id, foreign.id

        client.cookies.set(COOKIE_NAME, create_session_cookie(settings, "other"))
        listed = client.get("/api/tasks")
        detail = client.get(f"/api/tasks/{foreign_id}")
        retried = client.post(f"/api/tasks/{foreign_id}/retry")

    assert [item["id"] for item in listed.json()] == [owned_id]
    assert detail.status_code == 404
    assert retried.status_code == 404


def test_restart_marks_only_interrupted_text_step_retryable_and_resume_skips_completed_step(
    tmp_path: Path,
) -> None:
    """Changing recovery to replay completed work, or to ignore step state, breaks this."""
    from app.database import create_engine_and_session
    from app.domain.agent_schemas import AgentState, AgentStepState
    from app.domain.enums import ModelMode, RiskLevel, RunStatus, TaskStatus
    from app.domain.models import AuditLog, Base, Conversation, SkillRun, Task, TaskRun, User
    from app.services.skill_registry import AGENT_EXECUTION_METADATA_KEY

    settings = secure_settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        conversation = Conversation(
            user_id="pilot",
            title="恢复上架草稿",
            active_model_mode=ModelMode.MANUAL_GLM,
        )
        session.add(conversation)
        session.flush()
        task = Task(
            user_id="pilot",
            conversation_id=conversation.id,
            title="恢复上架草稿",
            skill_name="listing_prepare_workflow",
            status=TaskStatus.RUNNING,
        )
        session.add(task)
        session.flush()
        first_output = {
            "product": {"name": "316 不锈钢保温杯"},
            "attributes": {"material": "316 stainless steel"},
            "evidence": ["用户输入"],
            "missing_fields": [],
        }
        first_key = f"{task.id}:prepare-product-data:v1"
        second_key = f"{task.id}:prepare-listing-draft:v1"
        state = AgentState(
            goal="恢复上架草稿",
            scenario="manufacturing",
            entities={},
            missing_fields=[],
            workflow_key="listing_prepare_workflow",
            steps=[
                AgentStepState(
                    step_key="prepare-product-data",
                    skill_name="product_data_prepare",
                    status="completed",
                    input={"text": "恢复上架草稿"},
                    output=first_output,
                    idempotency_key=first_key,
                ),
                AgentStepState(
                    step_key="prepare-listing-draft",
                    skill_name="listing_draft_prepare",
                    status="interrupted",
                    idempotency_key=second_key,
                ),
            ],
            next_step_index=1,
        )
        task.input_json = {
            "agent_state": state.model_dump(mode="json"),
            "execution": {"model_mode": "manual-glm", "reasoning_effort": "low"},
        }
        run = TaskRun(task_id=task.id, attempt=1, status=RunStatus.RUNNING)
        session.add(run)
        session.flush()
        session.add(
            SkillRun(
                task_run_id=run.id,
                skill_name="product_data_prepare",
                skill_version="1.0.0",
                risk_level=RiskLevel.LOW,
                input_json={
                    "text": "恢复上架草稿",
                    AGENT_EXECUTION_METADATA_KEY: {
                        "step_key": "prepare-product-data",
                        "idempotency_key": first_key,
                        "skill_version": "1.0.0",
                    },
                },
                output_json=first_output,
                status=RunStatus.COMPLETED,
            )
        )
        session.commit()
        task_id, run_id = task.id, run.id

    gateway = RecoveryGateway()
    from app.main import create_app

    restarted = create_app(settings, model_gateway_factory=lambda _session: gateway)
    with TestClient(restarted) as client:
        with restarted.state.session_factory() as session:
            recovered_task = session.get(Task, task_id)
            recovered_state = AgentState.model_validate(recovered_task.input_json["agent_state"])
            recovery_audit = session.query(AuditLog).filter_by(
                action="recovery.safe_text_retry",
                target_type="task",
                target_id=task_id,
            ).one()
            assert recovered_task.status == TaskStatus.NEEDS_ATTENTION
            assert session.get(TaskRun, run_id).status == RunStatus.INTERRUPTED
            assert recovered_state.steps[0].status == "completed"
            assert recovered_state.steps[1].status == "failed_retryable"
            assert recovery_audit.actor_id == "system:recovery"
            assert recovery_audit.details_json["decision_type"] == "safe_text_retry"

        assert client.post(
            "/api/session", json={"access_token": "internal-secret-token"}
        ).status_code == 200
        resumed = client.post(f"/api/tasks/{task_id}/resume")

        assert resumed.status_code == 200
        assert resumed.json()["task"]["status"] == "completed"

        # 第二次业务步骤 + 完成后的自然语言总结各一次模型调用
        assert len(gateway.requests) == 2
    with session_factory() as session:
        product_data_runs = session.query(SkillRun).filter_by(
            skill_name="product_data_prepare"
        ).count()
        listing_runs = session.query(SkillRun).filter_by(
            skill_name="listing_draft_prepare"
        ).count()
    assert product_data_runs == 1
    assert listing_runs == 1


@pytest.mark.parametrize("persisted_status", ["running", "possibly_billed"])
def test_restart_preserves_possibly_billed_image_step_without_provider_replay(
    tmp_path: Path,
    persisted_status: str,
) -> None:
    """Downgrading possibly_billed to retryable would permit a duplicate paid call."""
    from app.database import create_engine_and_session
    from app.domain.agent_schemas import AgentState, AgentStepState
    from app.domain.enums import RunStatus, TaskStatus
    from app.domain.models import AuditLog, Base, Task, TaskRun, User

    settings = secure_settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        task = Task(
            user_id="pilot",
            title="可能已计费的图片",
            skill_name="product_asset_workflow",
            status=TaskStatus.RUNNING,
        )
        session.add(task)
        session.flush()
        state = AgentState(
            goal="生成商品主图",
            scenario="manufacturing",
            entities={},
            missing_fields=[],
            workflow_key="product_asset_workflow",
            steps=[
                AgentStepState(
                    step_key="generate-product-image",
                    skill_name="product_image_generate",
                    status=persisted_status,
                    idempotency_key=f"{task.id}:generate-product-image:v1",
                )
            ],
            next_step_index=0,
        )
        task.input_json = {"agent_state": state.model_dump(mode="json")}
        run = TaskRun(task_id=task.id, attempt=1, status=RunStatus.RUNNING)
        session.add(run)
        session.commit()
        task_id = task.id

    images = NoCallImages()
    from app.main import create_app

    restarted = create_app(
        settings,
        model_gateway_factory=lambda _session: RecoveryGateway(),
        image_client=type("ImageClient", (), {"images": images})(),
    )
    with TestClient(restarted):
        with restarted.state.session_factory() as session:
            recovered_task = session.get(Task, task_id)
            recovered_state = AgentState.model_validate(recovered_task.input_json["agent_state"])
            audit = session.query(AuditLog).filter_by(
                action="recovery.possibly_billed",
                target_type="task",
                target_id=task_id,
            ).one()
            assert recovered_task.status == TaskStatus.NEEDS_ATTENTION
            assert recovered_state.steps[0].status == "possibly_billed"
            assert audit.actor_id == "system:recovery"
            assert audit.details_json["decision_type"] == "possibly_billed"

    assert images.requests == []


def test_restart_expires_waiting_confirmation_into_manual_attention_without_replay(
    tmp_path: Path,
) -> None:
    """Expiring only the confirmation would strand its Task in a dead waiting state."""
    from app.database import create_engine_and_session
    from app.domain.agent_schemas import AgentState, AgentStepState
    from app.domain.enums import ConfirmationStatus, RiskLevel, TaskStatus
    from app.domain.models import AuditLog, Base, ConfirmationRequest, Task, User

    settings = secure_settings(tmp_path)
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        task = Task(
            user_id="pilot",
            title="等待生图确认",
            skill_name="product_asset_workflow",
            status=TaskStatus.WAITING_CONFIRMATION,
        )
        session.add(task)
        session.flush()
        step_key = "generate-product-image"
        idempotency_key = f"{task.id}:{step_key}:v1"
        state = AgentState(
            goal="生成商品主图",
            scenario="manufacturing",
            entities={},
            missing_fields=[],
            workflow_key="product_asset_workflow",
            steps=[
                AgentStepState(
                    step_key=step_key,
                    skill_name="product_image_generate",
                    status="waiting_confirmation",
                    idempotency_key=idempotency_key,
                )
            ],
            next_step_index=0,
        )
        task.input_json = {"agent_state": state.model_dump(mode="json")}
        confirmation = ConfirmationRequest(
            task_id=task.id,
            action_type="generate_paid_assets",
            risk_level=RiskLevel.MEDIUM,
            summary="生成一张商品主图",
            payload_json={
                "step_key": step_key,
                "idempotency_key": idempotency_key,
            },
            status=ConfirmationStatus.PENDING,
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        session.add(confirmation)
        session.commit()
        task_id, confirmation_id = task.id, confirmation.id

    images = NoCallImages()
    from app.main import create_app

    restarted = create_app(
        settings,
        model_gateway_factory=lambda _session: RecoveryGateway(),
        image_client=type("ImageClient", (), {"images": images})(),
    )
    with TestClient(restarted):
        with restarted.state.session_factory() as session:
            recovered_task = session.get(Task, task_id)
            recovered_confirmation = session.get(ConfirmationRequest, confirmation_id)
            recovered_state = AgentState.model_validate(recovered_task.input_json["agent_state"])
            audit = session.query(AuditLog).filter_by(
                action="recovery.confirmation_expired",
                target_type="confirmation",
                target_id=confirmation_id,
            ).one()

            assert recovered_confirmation.status == ConfirmationStatus.EXPIRED
            assert recovered_task.status == TaskStatus.NEEDS_ATTENTION
            assert recovered_task.error_json == {
                "code": "confirmation_expired",
                "message": "确认已过期，需要人工检查后再决定是否继续。",
            }
            assert recovered_state.steps[0].status == "needs_attention"
            assert session.query(ConfirmationRequest).filter_by(task_id=task_id).count() == 1
            assert audit.actor_id == "system:recovery"
            assert audit.details_json["task_status"] == "needs_attention"

    assert images.requests == []

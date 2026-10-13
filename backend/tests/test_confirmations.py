from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.domain.schemas import ModelRunResult, UsageBreakdown


class FakeGateway:
    def run(self, request):
        return ModelRunResult(
            response_id="resp_confirmation_chat",
            model="gpt-5.6-luna",
            output_text="我已记录你的回复，但仍需点击确认按钮。",
            usage=UsageBreakdown(total_tokens=18),
            latency_ms=10,
            raw_status="completed",
        )


def settings_for(tmp_path: Path):
    from app.config import Settings

    return Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )


def test_approval_is_versioned_idempotent_and_audited(tmp_path: Path) -> None:
    try:
        from app.services.confirmation_gate import ConfirmationGate, ConfirmationVersionConflict
    except ModuleNotFoundError:
        ConfirmationGate = ConfirmationVersionConflict = None
    from app.database import create_engine_and_session
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import AuditLog, Base, Task, User

    assert ConfirmationGate is not None and ConfirmationVersionConflict is not None, (
        "confirmation gate is missing"
    )
    engine, session_factory = create_engine_and_session(settings_for(tmp_path))
    Base.metadata.create_all(engine)
    with session_factory() as session:
        session.add(User(id="pilot", display_name="试用用户"))
        task = Task(user_id="pilot", title="发布商品", status=TaskStatus.WAITING_CONFIRMATION)
        session.add(task)
        session.flush()
        gate = ConfirmationGate(session)
        pending = gate.request(
            task_id=task.id,
            user_id="pilot",
            action_type="listing.publish",
            risk_level=RiskLevel.HIGH,
            summary="发布保温杯商品",
            payload={"sku": "CUP-001"},
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        session.commit()

        first = gate.approve(
            pending.id,
            version=1,
            actor_id="pilot",
            idempotency_key="approve-001",
        )
        session.commit()
        repeated = gate.approve(
            pending.id,
            version=1,
            actor_id="pilot",
            idempotency_key="approve-001",
        )

        with pytest.raises(ConfirmationVersionConflict):
            gate.approve(
                pending.id,
                version=1,
                actor_id="pilot",
                idempotency_key="approve-002",
            )
        audit_count = session.scalar(select(func.count(AuditLog.id)))

    assert first.model_dump() == repeated.model_dump()
    assert first.status.value == "approved"
    assert audit_count == 1
    assert task.status == TaskStatus.QUEUED


def test_plain_chat_text_cannot_release_pending_confirmation(tmp_path: Path) -> None:
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task
    from app.main import create_app
    from app.services.confirmation_gate import ConfirmationGate

    app = create_app(settings_for(tmp_path), model_gateway_factory=lambda _: FakeGateway())
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            task = Task(user_id="pilot", title="联系供应商", status=TaskStatus.WAITING_CONFIRMATION)
            session.add(task)
            session.flush()
            pending = ConfirmationGate(session).request(
                task_id=task.id,
                user_id="pilot",
                action_type="supplier.contact",
                risk_level=RiskLevel.HIGH,
                summary="向供应商发送询价消息",
                payload={"message": "请报价"},
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            session.commit()
            pending_id = pending.id
        conversation_id = client.post(
            "/api/conversations",
            json={"title": "确认测试", "model_mode": "manual-glm"},
        ).json()["id"]
        client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "content": "可以，继续",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )

        with app.state.session_factory() as session:
            saved = session.get(type(pending), pending_id)

    assert saved.status.value == "pending"


def test_confirmation_api_updates_missing_info_and_requires_latest_version(tmp_path: Path) -> None:
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task
    from app.main import create_app
    from app.services.confirmation_gate import ConfirmationGate

    app = create_app(settings_for(tmp_path), model_gateway_factory=lambda _: FakeGateway())
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            task = Task(user_id="pilot", title="发送询价", status=TaskStatus.WAITING_CONFIRMATION)
            session.add(task)
            session.flush()
            pending = ConfirmationGate(session).request(
                task_id=task.id,
                user_id="pilot",
                action_type="supplier.contact",
                risk_level=RiskLevel.HIGH,
                summary="向供应商发送询价",
                payload={"message": "请报价"},
                missing_fields=["recipient"],
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            session.commit()
            confirmation_id = pending.id

        updated = client.post(
            f"/api/confirmations/{confirmation_id}/information",
            json={"version": 1, "values": {"recipient": "supplier-001"}},
        )
        stale = client.post(
            f"/api/confirmations/{confirmation_id}/approve",
            json={"version": 1, "idempotency_key": "approve-stale"},
        )
        approved = client.post(
            f"/api/confirmations/{confirmation_id}/approve",
            json={"version": 2, "idempotency_key": "approve-current"},
        )
        repeated = client.post(
            f"/api/confirmations/{confirmation_id}/approve",
            json={"version": 2, "idempotency_key": "approve-current"},
        )

    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["missing_fields"] == []
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "confirmation_version_conflict"
    assert approved.status_code == 200
    assert approved.json() == repeated.json()
    assert approved.json()["status"] == "approved"


def test_confirmations_are_visible_and_resolvable_only_by_their_owner(tmp_path: Path) -> None:
    from app.domain.enums import ConfirmationStatus, RiskLevel, TaskStatus
    from app.domain.models import ConfirmationRequest, Task, User
    from app.main import create_app
    from app.services.session_service import COOKIE_NAME, create_session_cookie

    settings = settings_for(tmp_path).model_copy(update={"session_required": True})
    app = create_app(settings, model_gateway_factory=lambda _: FakeGateway())
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            session.add(User(id="other", display_name="另一位用户"))
            owned_task = Task(user_id="other", title="我的确认", status=TaskStatus.WAITING_CONFIRMATION)
            foreign_task = Task(user_id="pilot", title="他人的确认", status=TaskStatus.WAITING_CONFIRMATION)
            session.add_all([owned_task, foreign_task])
            session.flush()
            expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
            owned = ConfirmationRequest(
                task_id=owned_task.id,
                action_type="listing.publish",
                risk_level=RiskLevel.HIGH,
                summary="我的确认",
                payload_json={},
                status=ConfirmationStatus.PENDING,
                expires_at=expires_at,
            )
            foreign = ConfirmationRequest(
                task_id=foreign_task.id,
                action_type="listing.publish",
                risk_level=RiskLevel.HIGH,
                summary="他人的确认",
                payload_json={},
                status=ConfirmationStatus.PENDING,
                expires_at=expires_at,
            )
            session.add_all([owned, foreign])
            session.commit()
            owned_id, foreign_id = owned.id, foreign.id

        client.cookies.set(COOKIE_NAME, create_session_cookie(settings, "other"))
        listed = client.get("/api/confirmations")
        detail = client.get(f"/api/confirmations/{foreign_id}")
        blank_rejected = client.post(
            f"/api/confirmations/{foreign_id}/reject",
            json={"version": 1, "idempotency_key": "foreign-blank-reject", "reason": " "},
        )
        information = client.post(
            f"/api/confirmations/{foreign_id}/information",
            json={"version": 1, "values": {}},
        )
        approved = client.post(
            f"/api/confirmations/{foreign_id}/approve",
            json={"version": 1, "idempotency_key": "foreign-approve"},
        )
        rejected = client.post(
            f"/api/confirmations/{foreign_id}/reject",
            json={"version": 1, "idempotency_key": "foreign-reject", "reason": "不允许"},
        )

    assert [item["id"] for item in listed.json()] == [owned_id]
    assert detail.status_code == 404
    assert blank_rejected.status_code == 404
    assert information.status_code == 404
    assert approved.status_code == 404
    assert rejected.status_code == 404


def test_confirmation_request_cannot_change_another_users_task(tmp_path: Path) -> None:
    from app.database import create_engine_and_session
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Base, Task, User
    from app.services.confirmation_gate import ConfirmationGate

    engine, session_factory = create_engine_and_session(settings_for(tmp_path))
    Base.metadata.create_all(engine)
    with session_factory() as session:
        session.add_all([
            User(id="pilot", display_name="Pilot"),
            User(id="other", display_name="Other"),
        ])
        foreign_task = Task(user_id="pilot", title="Foreign task", status=TaskStatus.RUNNING)
        session.add(foreign_task)
        session.commit()

        with pytest.raises(LookupError):
            ConfirmationGate(session).request(
                task_id=foreign_task.id,
                user_id="other",
                action_type="listing.publish",
                risk_level=RiskLevel.HIGH,
                summary="Foreign confirmation",
                payload={},
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )

        session.refresh(foreign_task)
        assert foreign_task.status == TaskStatus.RUNNING

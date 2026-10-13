from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient


def build_usage_context(tmp_path: Path, *, admin_key: str | None = None):
    from app.config import Settings
    from app.database import create_engine_and_session
    from app.domain.enums import RunStatus, TaskStatus
    from app.domain.models import Base, ImageCall, ModelCall, PriceSnapshot, SkillRun, Task, TaskRun, User

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        openai_admin_key=admin_key,
        openai_project_id="proj-pilot",
    )
    engine, session_factory = create_engine_and_session(settings)
    Base.metadata.create_all(engine)
    session = session_factory()
    session.add(User(id="pilot", display_name="试用用户"))
    task = Task(user_id="pilot", title="素材规划", skill_name="product_asset_plan", status=TaskStatus.COMPLETED)
    session.add(task)
    session.flush()
    task_run = TaskRun(task_id=task.id, attempt=1, status=RunStatus.COMPLETED)
    session.add(task_run)
    session.flush()
    skill_run = SkillRun(
        task_run_id=task_run.id,
        skill_name="product_asset_plan",
        skill_version="1.0.0",
        risk_level="medium",
        input_json={},
        output_json={},
        status=RunStatus.COMPLETED,
    )
    session.add(skill_run)
    session.flush()
    called_at = datetime(2026, 9, 1, 8, tzinfo=timezone.utc)
    session.add(ModelCall(
        task_run_id=task_run.id,
        skill_run_id=skill_run.id,
        model="gpt-5.6-terra",
        reasoning_effort="medium",
        input_tokens=100,
        cached_input_tokens=0,
        output_tokens=50,
        reasoning_tokens=10,
        total_tokens=150,
        latency_ms=1200,
        status=RunStatus.COMPLETED,
        created_at=called_at,
    ))
    image_call = ImageCall(
        task_id=task.id,
        task_run_id=task_run.id,
        model="gpt-image-2",
        prompt="白底主图",
        size="1024x1024",
        quality="low",
        slot_key="main-1",
        usage_json={"input_tokens": 7, "output_tokens": 100},
        latency_ms=2800,
        status=RunStatus.COMPLETED,
        created_at=called_at,
    )
    session.add(image_call)
    session.flush()
    session.add(SkillRun(
        task_run_id=task_run.id,
        skill_name="product_image_generate",
        skill_version="1.0.0",
        risk_level="medium",
        input_json={},
        output_json={"image_call_id": image_call.id},
        status=RunStatus.COMPLETED,
    ))
    session.add(PriceSnapshot(
        model="gpt-5.6-terra",
        input_price=Decimal("1.00"),
        cached_input_price=Decimal("0.10"),
        output_price=Decimal("2.00"),
        image_price_json={},
        effective_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
        source_url="https://example.invalid/text-pricing",
    ))
    session.add(PriceSnapshot(
        model="gpt-image-2",
        input_price=Decimal("0"),
        cached_input_price=Decimal("0"),
        output_price=Decimal("0"),
        image_price_json={"low:1024x1024": 0.01},
        effective_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
        source_url="https://example.invalid/image-pricing",
    ))
    session.commit()
    return settings, session, task


def test_summary_separates_text_and_image_estimates(tmp_path: Path) -> None:
    from app.services.usage_service import UsageService

    _, session, task = build_usage_context(tmp_path)
    summary = UsageService(session).summary(
        start="2026-09-01",
        end="2026-09-02",
        group_by="model",
    )

    assert summary["text"]["total_tokens"] == 150
    assert summary["images"]["generated_count"] == 1
    assert summary["text"]["estimated_cost"] == 0.0002
    assert summary["images"]["estimated_cost"] == 0.01
    assert summary["estimated_cost"]["total"] == 0.0102
    assert summary["estimated_cost"]["is_invoice_total"] is False
    assert {row["key"] for row in summary["groups"]} == {"gpt-5.6-terra", "gpt-image-2"}

    task_usage = UsageService(session).task_detail(task.id)
    assert task_usage["task_id"] == task.id
    assert task_usage["total_calls"] == 2
    session.close()


def test_summary_tracks_failures_and_median_latency(tmp_path: Path) -> None:
    from app.domain.enums import RunStatus
    from app.domain.models import ModelCall
    from app.services.usage_service import UsageService

    _, session, _ = build_usage_context(tmp_path)
    session.add(ModelCall(
        model="gpt-5.6-luna",
        reasoning_effort="low",
        latency_ms=400,
        status=RunStatus.FAILED,
        error_code="rate_limited",
        created_at=datetime(2026, 9, 1, 9, tzinfo=timezone.utc),
    ))
    session.commit()

    summary = UsageService(session).summary(start="2026-09-01", end="2026-09-02", group_by="day")
    assert summary["total_calls"] == 3
    assert summary["failed_calls"] == 1
    assert summary["failure_rate"] == 1 / 3
    assert summary["median_latency_ms"] == 1200
    session.close()


def test_summary_groups_agent_usage_by_task_and_actual_skill_without_invoice_claim(
    tmp_path: Path,
) -> None:
    """Mapping an image to its workflow name instead of its image Skill breaks this."""
    from app.domain.enums import RunStatus
    from app.domain.models import ModelCall, SkillRun, TaskRun
    from app.services.usage_service import UsageService

    _, session, task = build_usage_context(tmp_path)
    task_run_id = session.query(TaskRun.id).filter_by(task_id=task.id).scalar()
    asset_skill_run_id = session.query(SkillRun.id).filter_by(
        task_run_id=task_run_id,
        skill_name="product_asset_plan",
    ).scalar()
    session.add(ModelCall(
        task_run_id=task_run_id,
        skill_run_id=asset_skill_run_id,
        model="unpriced-test-model",
        reasoning_effort="low",
        input_tokens=500,
        output_tokens=200,
        total_tokens=700,
        latency_ms=10,
        status=RunStatus.COMPLETED,
        created_at=datetime(2026, 9, 1, 10, tzinfo=timezone.utc),
    ))
    session.commit()

    by_task = UsageService(session).summary(
        start="2026-09-01", end="2026-09-02", group_by="task"
    )
    by_skill = UsageService(session).summary(
        start="2026-09-01", end="2026-09-02", group_by="skill"
    )

    assert by_task["groups"] == [{
        "key": task.id,
        "call_count": 3,
        "failed_calls": 0,
        "text_tokens": 850,
        "images": 1,
        "estimated_cost": 0.0102,
    }]
    assert {row["key"] for row in by_skill["groups"]} == {
        "product_asset_plan",
        "product_image_generate",
    }
    assert by_skill["groups"][0]["call_count"] == 2
    assert by_skill["groups"][1]["call_count"] == 1
    assert by_task["estimated_cost"] == {
        "text": 0.0002,
        "images": 0.01,
        "total": 0.0102,
        "currency": "usd",
        "is_invoice_total": False,
    }
    session.close()


def test_usage_api_excludes_foreign_tasks_and_returns_404_for_foreign_detail(
    tmp_path: Path,
) -> None:
    """Removing current-user filters would expose another user's usage and task title."""
    from app.domain.enums import RunStatus, TaskStatus
    from app.domain.models import ImageCall, ModelCall, Task, TaskRun, User
    from app.main import create_app

    settings, session, owned_task = build_usage_context(tmp_path)
    session.add(User(id="other", display_name="另一位用户"))
    foreign = Task(
        user_id="other",
        title="其他用户的敏感任务",
        skill_name="store_diagnosis_workflow",
        status=TaskStatus.COMPLETED,
    )
    session.add(foreign)
    session.flush()
    foreign_run = TaskRun(task_id=foreign.id, attempt=1, status=RunStatus.COMPLETED)
    session.add(foreign_run)
    session.flush()
    called_at = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)
    session.add(ModelCall(
        task_run_id=foreign_run.id,
        model="foreign-model",
        reasoning_effort="low",
        total_tokens=999,
        status=RunStatus.COMPLETED,
        created_at=called_at,
    ))
    session.add(ImageCall(
        task_id=foreign.id,
        task_run_id=foreign_run.id,
        model="foreign-image",
        prompt="private",
        size="1024x1024",
        quality="low",
        status=RunStatus.COMPLETED,
        created_at=called_at,
    ))
    session.commit()
    foreign_id = foreign.id
    session.close()

    app = create_app(settings, model_gateway_factory=lambda _session: None)
    with TestClient(app) as client:
        assert client.post(
            "/api/session", json={"access_token": "test-access-token"}
        ).status_code == 200
        summary = client.get(
            "/api/usage/summary?start=2026-09-01&end=2026-09-02&group_by=task"
        )
        owned_detail = client.get(f"/api/usage/tasks/{owned_task.id}")
        foreign_detail = client.get(f"/api/usage/tasks/{foreign_id}")

    assert summary.status_code == 200
    assert [row["key"] for row in summary.json()["groups"]] == [owned_task.id]
    assert owned_detail.status_code == 200
    assert foreign_detail.status_code == 404
    assert "其他用户的敏感任务" not in foreign_detail.text


def test_usage_api_excludes_calls_with_inconsistent_ownership_chains(
    tmp_path: Path,
) -> None:
    """Valid foreign FKs must not smuggle a foreign Skill label into owned usage."""
    from app.domain.enums import RiskLevel, RunStatus, TaskStatus
    from app.domain.models import ImageCall, ModelCall, SkillRun, Task, TaskRun, User
    from app.main import create_app

    settings, session, owned_task = build_usage_context(tmp_path)
    owned_run = session.query(TaskRun).filter_by(task_id=owned_task.id).one()
    session.add(User(id="other", display_name="另一位用户"))
    foreign_task = Task(
        user_id="other",
        title="其他用户的任务",
        skill_name="foreign_workflow",
        status=TaskStatus.COMPLETED,
    )
    session.add(foreign_task)
    session.flush()
    foreign_run = TaskRun(
        task_id=foreign_task.id,
        attempt=1,
        status=RunStatus.COMPLETED,
    )
    session.add(foreign_run)
    session.flush()
    foreign_skill = SkillRun(
        task_run_id=foreign_run.id,
        skill_name="foreign_secret_skill",
        skill_version="1.0.0",
        risk_level=RiskLevel.LOW,
        input_json={},
        output_json={},
        status=RunStatus.COMPLETED,
    )
    session.add(foreign_skill)
    session.flush()
    called_at = datetime(2026, 9, 1, 15, tzinfo=timezone.utc)
    inconsistent_model = ModelCall(
        task_run_id=owned_run.id,
        skill_run_id=foreign_skill.id,
        model="corrupt-cross-linked-model",
        reasoning_effort="low",
        total_tokens=777,
        status=RunStatus.COMPLETED,
        created_at=called_at,
    )
    session.add(inconsistent_model)
    session.flush()
    inconsistent_image = ImageCall(
        task_id=owned_task.id,
        task_run_id=foreign_run.id,
        model="corrupt-cross-linked-image",
        prompt="must not be attributed",
        size="1024x1024",
        quality="low",
        status=RunStatus.COMPLETED,
        created_at=called_at,
    )
    session.add(inconsistent_image)
    session.flush()
    foreign_skill.output_json = {"image_call_id": inconsistent_image.id}
    session.commit()
    owned_task_id = owned_task.id
    session.close()

    app = create_app(settings, model_gateway_factory=lambda _session: None)
    with TestClient(app) as client:
        assert client.post(
            "/api/session", json={"access_token": "test-access-token"}
        ).status_code == 200
        summary = client.get(
            "/api/usage/summary?start=2026-09-01&end=2026-09-02&group_by=skill"
        )
        detail = client.get(f"/api/usage/tasks/{owned_task_id}")

    assert summary.status_code == 200
    assert summary.json()["total_calls"] == 2
    assert summary.json()["text"]["total_tokens"] == 150
    assert summary.json()["images"]["generated_count"] == 1
    assert {row["key"] for row in summary.json()["groups"]} == {
        "product_asset_plan",
        "product_image_generate",
    }
    assert detail.status_code == 200
    assert detail.json()["total_calls"] == 2
    assert "foreign_secret_skill" not in summary.text
    assert "foreign_secret_skill" not in detail.text
    assert "corrupt-cross-linked" not in summary.text
    assert "corrupt-cross-linked" not in detail.text


def test_reconciliation_is_unavailable_without_admin_key(tmp_path: Path) -> None:
    from app.services.usage_reconciler import UsageReconciler

    settings, session, _ = build_usage_context(tmp_path)
    result = UsageReconciler(settings, session).reconcile("2026-09-01", "2026-09-02")

    assert result["status"] == "unavailable"
    assert result["reason"] == "openai_admin_key_missing"
    session.close()


class FakeUsageEndpoint:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(model_dump=lambda mode=None: self.payload)


def test_reconciliation_persists_official_cost_and_difference(tmp_path: Path) -> None:
    from app.domain.models import UsageReconciliation
    from app.services.usage_reconciler import UsageReconciler

    settings, session, _ = build_usage_context(tmp_path, admin_key="admin-test-key")
    completions = FakeUsageEndpoint({"data": [{"results": [{"input_tokens": 100, "output_tokens": 50}]}]})
    images = FakeUsageEndpoint({"data": [{"results": [{"images": 1}]}]})
    costs = FakeUsageEndpoint({"data": [{"results": [{"amount": {"value": 0.02, "currency": "usd"}}]}]})
    fake_client = SimpleNamespace(admin=SimpleNamespace(organization=SimpleNamespace(usage=SimpleNamespace(
        completions=completions,
        images=images,
        costs=costs,
    ))))

    result = UsageReconciler(settings, session, client=fake_client).reconcile("2026-09-01", "2026-09-02")

    assert result["status"] == "warning"
    assert result["official_cost_usd"] == 0.02
    assert result["difference"]["absolute_usd"] == 0.0098
    assert session.query(UsageReconciliation).count() == 1
    assert costs.calls[0]["project_ids"] == ["proj-pilot"]
    session.close()

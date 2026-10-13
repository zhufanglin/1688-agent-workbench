from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.domain.schemas import ModelRunResult, UsageBreakdown


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"pilot-workflow-image"


class RecordingGateway:
    def __init__(self, session) -> None:
        self.session = session

    def run(self, request):
        from app.domain.enums import RunStatus
        from app.repositories.usage import UsageRepository

        output = {
            "product": {"name": "316 不锈钢保温杯"},
            "attributes": {"material": "316 stainless steel"},
            "evidence": ["uploaded product.csv"],
            "missing_fields": ["容量"],
        }
        UsageRepository(self.session).record_model_call(
            model="gpt-5.6-terra",
            reasoning_effort=request.reasoning_effort,
            response_id="resp-workflow",
            task_run_id=request.task_run_id,
            skill_run_id=request.skill_run_id,
            status=RunStatus.COMPLETED,
            input_tokens=80,
            output_tokens=40,
            total_tokens=120,
            latency_ms=35,
        )
        return ModelRunResult(
            response_id="resp-workflow",
            model="gpt-5.6-terra",
            output_text=json.dumps(output, ensure_ascii=False),
            usage=UsageBreakdown(input_tokens=80, output_tokens=40, total_tokens=120),
            latency_ms=35,
            raw_status="completed",
        )


class FakeImages:
    def generate(self, **kwargs):
        return SimpleNamespace(
            id="img-workflow",
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage={"input_tokens": 5, "output_tokens": 100},
        )

    def edit(self, **kwargs):
        return self.generate(**kwargs)


def workflow_settings(tmp_path: Path):
    from app.config import Settings

    return Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="workflow-access-token",
        safety_hash_secret="workflow-safety-secret",
        session_required=True,
    )


def test_complete_pilot_workflow_persists_across_restart(tmp_path: Path) -> None:
    from app.domain.enums import RiskLevel, TaskStatus
    from app.domain.models import Task
    from app.main import create_app
    from app.services.confirmation_gate import ConfirmationGate

    settings = workflow_settings(tmp_path)
    app = create_app(
        settings,
        model_gateway_factory=lambda session: RecordingGateway(session),
        image_client=SimpleNamespace(images=FakeImages()),
    )
    with TestClient(app) as client:
        assert client.post("/api/session", json={"access_token": "workflow-access-token"}).status_code == 200
        conversation_id = client.post("/api/conversations", json={"title": "完整试用", "model_mode": "manual-glm"}).json()["id"]
        uploaded = client.post("/api/files", files={"file": ("product.csv", b"name,material\ncup,316", "text/csv")})
        assert uploaded.status_code == 201
        file_id = uploaded.json()["id"]
        skill = client.post(f"/api/conversations/{conversation_id}/messages", json={
            "content": "整理上传的商品资料",
            "model_mode": "manual-glm",
            "reasoning_effort": "medium",
            "skill_name": "product_data_prepare",
            "skill_payload": {"file_ids": [file_id]},
        })
        assert skill.status_code == 200
        task_id = skill.json()["assistant"]["content"]["task_id"]

        with app.state.session_factory() as session:
            gated_task = Task(user_id="pilot", title="发布草稿", status=TaskStatus.WAITING_CONFIRMATION)
            session.add(gated_task)
            session.flush()
            confirmation = ConfirmationGate(session).request(
                task_id=gated_task.id,
                user_id="pilot",
                action_type="listing.publish",
                risk_level=RiskLevel.HIGH,
                summary="发布商品草稿",
                payload={"sku": "CUP-001"},
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            session.commit()
            confirmation_id = confirmation.id
        approved = client.post(f"/api/confirmations/{confirmation_id}/approve", json={"version": 1, "idempotency_key": "workflow-approve"})
        assert approved.json()["status"] == "approved"

        generated = client.post("/api/images/generate", json={
            "task_id": task_id,
            "prompt": "白底真实保温杯主图",
            "size": "1024x1024",
            "quality": "low",
            "reference_file_ids": [],
            "slot_key": "main-1",
        })
        assert generated.status_code == 201
        accepted = client.post(f"/api/images/{generated.json()['image_call_id']}/accept")
        assert accepted.json()["accepted"] is True
        usage = client.get("/api/usage/summary?start=2020-01-01&end=2030-01-01&group_by=model")
        audit = client.get("/api/audit")
        assert usage.json()["text"]["total_tokens"] == 120
        assert usage.json()["images"]["generated_count"] == 1
        assert audit.json()["total"] >= 3

    restarted = create_app(
        settings,
        model_gateway_factory=lambda session: RecordingGateway(session),
        image_client=SimpleNamespace(images=FakeImages()),
    )
    with TestClient(restarted) as client:
        client.post("/api/session", json={"access_token": "workflow-access-token"})
        detail = client.get(f"/api/conversations/{conversation_id}")
        files = client.get("/api/files")
        images = client.get(f"/api/images?task_id={task_id}")

    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 2
    assert any(item["id"] == file_id for item in files.json())
    assert images.json()[0]["accepted"] is True

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"task-9-fake-agent-image"


def _asset_plan() -> dict:
    def slot(prefix: str, index: int, *, strategy: str = "reuse") -> dict:
        return {
            "slot_key": f"{prefix}-{index}",
            "purpose": f"{prefix} purpose {index}",
            "source_strategy": strategy,
            "prompt_brief": f"保温杯 {prefix} 画面 {index}",
        }

    return {
        "main_images": [
            slot("main", 1, strategy="generate"),
            *[slot("main", index) for index in range(2, 7)],
        ],
        "detail_images": [slot("detail", index) for index in range(1, 9)],
        "sku_images": [],
    }


class FakeChatCompletions:
    """Fake the Ark HTTP boundary while keeping ModelGateway and usage recording real.

    GLM 走方舟 **chat 协议**：入参是 `messages`，返回是 `choices[0].message`。
    """

    def __init__(self) -> None:
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        system_text = kwargs["messages"][0]["content"]
        if "判断能否交给已有工作流执行" in system_text:
            output = {
                "scenario": "manufacturing",
                "goal": "规划并生成保温杯商品素材",
                "entities": {},
                "missing_fields": [],
                "suggested_skill": "product_asset_plan",
            }
        elif "把商品原始资料标准化" in system_text:
            output = {
                "product": {"name": "316 不锈钢保温杯"},
                "attributes": {"material": "316 stainless steel"},
                "evidence": ["用户输入"],
                "missing_fields": [],
            }
        elif "规划 6 张主图" in system_text:
            output = _asset_plan()
        elif "系统刚刚为用户完成了一项业务任务" in system_text:
            output = "素材规划与主图生成已完成，已为你保存商品资料与一张主图。"
        else:
            raise AssertionError(f"unexpected fake model request: {system_text}")
        return SimpleNamespace(
            id=f"fake-response-{len(self.requests)}",
            model=kwargs["model"],
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(output, ensure_ascii=False)),
                finish_reason="stop",
            )],
            usage=SimpleNamespace(
                prompt_tokens=10,
                completion_tokens=20,
                total_tokens=30,
                prompt_tokens_details=SimpleNamespace(cached_tokens=0),
                completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
            ),
        )


class FakeImages:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    def generate(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(
            id="fake-image-response-1",
            data=[SimpleNamespace(b64_json=base64.b64encode(PNG_BYTES).decode())],
            usage={"generated_images": 1},
        )


def test_fake_agent_task_links_usage_groups_image_and_audits_confirmation(
    tmp_path: Path,
) -> None:
    """Dropping task/Skill IDs, task grouping, or decision audit breaks this flow."""
    from app.config import Settings
    from app.domain.models import AuditLog, ImageCall, ModelCall, SkillRun
    from app.main import create_app
    from app.repositories.usage import UsageRepository
    from app.services.model_gateway import ModelGateway
    from app.services.usage_recorder import UsageRecorder

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="task-9-access-token",
        safety_hash_secret="task-9-safety-secret",
        session_required=True,
    )
    responses = FakeChatCompletions()
    model_client = SimpleNamespace(chat=SimpleNamespace(completions=responses))
    images = FakeImages()

    def gateway_factory(session):
        return ModelGateway(
            client=model_client,
            settings=settings,
            usage_recorder=UsageRecorder(UsageRepository(session)),
            sleep=lambda _delay: None,
        )

    app = create_app(
        settings,
        model_gateway_factory=gateway_factory,
        image_client=SimpleNamespace(images=images),
    )
    with TestClient(app) as client:
        assert client.post(
            "/api/session", json={"access_token": "task-9-access-token"}
        ).status_code == 200
        conversation = client.post(
            "/api/conversations",
            json={"title": "Task 9 fake flow", "model_mode": "manual-glm"},
        )
        assert conversation.status_code == 201
        conversation_id = conversation.json()["id"]

        turn = client.post(
            f"/api/conversations/{conversation_id}/agent/messages",
            json={
                "content": "为 316 不锈钢保温杯规划素材并生成一张主图",
                "model_mode": "manual-glm",
                "reasoning_effort": "low",
            },
        )
        assert turn.status_code == 200
        body = turn.json()
        task_id = body["task"]["id"]
        confirmation = body["confirmation"]
        assert body["task"]["status"] == "waiting_confirmation"
        assert confirmation["action_type"] == "generate_paid_assets"
        assert images.requests == []

        approved = client.post(
            f"/api/confirmations/{confirmation['id']}/approve",
            json={"version": confirmation["version"], "idempotency_key": "task-9-approve"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"

        resumed = client.post(f"/api/tasks/{task_id}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["task"]["status"] == "completed"
        assert len(images.requests) == 1

        by_task = client.get(
            "/api/usage/summary?start=2020-01-01&end=2030-01-01&group_by=task"
        )
        by_skill = client.get(
            "/api/usage/summary?start=2020-01-01&end=2030-01-01&group_by=skill"
        )
        assert by_task.status_code == 200
        assert by_skill.status_code == 200

        with app.state.session_factory() as session:
            model_calls = session.query(ModelCall).all()
            # 完成后的自然语言总结请求不带任务上下文，是 taskless 记录，
            # 任务/技能维度的计费分组只看链路内的 3 次调用
            task_scoped_calls = [call for call in model_calls if call.task_run_id]
            model_skill_names = {
                session.get(SkillRun, call.skill_run_id).skill_name
                for call in task_scoped_calls
            }
            image_call = session.query(ImageCall).one()
            decision = session.query(AuditLog).filter_by(
                action="confirmation.approved",
                target_type="confirmation",
                target_id=confirmation["id"],
            ).one()

            assert len(model_calls) == 4
            assert len(task_scoped_calls) == 3
            assert all(call.task_run_id and call.skill_run_id for call in task_scoped_calls)
            assert model_skill_names == {
                "intent_extract",
                "product_data_prepare",
                "product_asset_plan",
            }
            assert image_call.task_id == task_id
            assert image_call.task_run_id is not None
            assert decision.actor_id == "pilot"
            assert decision.details_json["action_type"] == "generate_paid_assets"

    assert by_task.json()["groups"] == [{
        "key": task_id,
        "call_count": 4,
        "failed_calls": 0,
        "text_tokens": 90,
        "images": 1,
        "estimated_cost": 0.0,
    }]
    skill_groups = {row["key"]: row for row in by_skill.json()["groups"]}
    assert skill_groups["product_image_generate"]["images"] == 1
    assert skill_groups["intent_extract"]["text_tokens"] == 30
    assert skill_groups["product_data_prepare"]["text_tokens"] == 30
    assert skill_groups["product_asset_plan"]["text_tokens"] == 30
    assert by_task.json()["estimated_cost"]["total"] == 0
    assert by_task.json()["estimated_cost"]["is_invoice_total"] is False
    # 意图 + 商品资料 + 素材规划 + 完成态自然语言总结共 4 次模型请求
    assert len(responses.requests) == 4

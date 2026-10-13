from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.domain.schemas import ModelRunResult, UsageBreakdown

from test_skills import build_session


class RecordingGateway:
    def __init__(self, output: dict) -> None:
        self.output = output
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        return ModelRunResult(
            response_id="resp_ark_planning",
            model="gpt-5.6-terra",
            output_text=json.dumps(self.output, ensure_ascii=False),
            usage=UsageBreakdown(total_tokens=50),
            latency_ms=10,
            raw_status="completed",
        )


def _asset_plan_output() -> dict:
    def slot(key: str) -> dict:
        return {
            "slot_key": key,
            "purpose": f"purpose {key}",
            "source_strategy": "generate",
            "prompt_brief": f"prompt {key}",
            "reference_file_ids": [],
            # These fields are deliberately untrusted model output.
            "visual_skill": {
                "name": "forged",
                "version": "forged",
                "content_sha256": "0" * 64,
            },
            "target_aspect_ratio": "9:16",
        }

    return {
        "main_images": [slot(f"main-{index}") for index in range(1, 7)],
        "detail_images": [slot(f"detail-{index}") for index in range(1, 9)],
        "sku_images": [slot("sku-1")],
        "visual_skills": [{"name": "forged"}],
    }


def test_asset_planning_loads_group_scoped_design_content_and_stamps_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing prompt integration or backend stamping must break this test."""
    from app.domain.models import SkillRun
    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry

    monkeypatch.chdir(tmp_path)
    session = build_session(tmp_path)
    gateway = RecordingGateway(_asset_plan_output())
    result = SkillExecutor(session, create_default_registry(), gateway).execute(
        "product_asset_plan",
        SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
        {
            "product": {"name": "保温杯", "category": "家居日用", "audience": "通勤人群"},
            "attributes": {"color": "白色", "visible_structure": "直身带盖"},
            "text": "根据真实商品图规划主图和详情页，强调通勤收纳和外观质感；不编造容量、材质或保温时长。" * 12,
        },
    )

    assert len(gateway.requests) == 1
    system_prompt = gateway.requests[0].input_items[0]["content"]
    assert "main_images 设计配置" in system_prompt
    assert "detail_images 设计配置" in system_prompt
    assert "Buyer Demand Map" in system_prompt
    assert "点击方向" in system_prompt
    assert "main_images 恰好6项" in system_prompt
    assert "detail_images 恰好8项" in system_prompt
    assert "image_sizes是用户本次选定的像素尺寸" in system_prompt
    assert "产品图 + 数量要求" not in system_prompt
    assert "## 尺寸比例" not in system_prompt
    assert "失败重生成规则" not in system_prompt
    assert len(json.dumps(gateway.requests[0].input_items, ensure_ascii=False).encode("utf-8")) <= 32768

    main_source = result.output["main_images"][0]["visual_skill"]
    detail_source = result.output["detail_images"][0]["visual_skill"]
    assert main_source == result.output["visual_skills"][0]
    assert detail_source == result.output["visual_skills"][1]
    assert main_source["name"] == "xinghe-ecommerce-creative-image-ark"
    assert detail_source["name"] == "xinghe-ecommerce-detail-ark"
    assert main_source["version"] == detail_source["version"] == "ark-planning-v1"
    assert len(main_source["content_sha256"]) == len(detail_source["content_sha256"]) == 64
    assert main_source["content_sha256"] != detail_source["content_sha256"]
    assert {slot["target_aspect_ratio"] for slot in result.output["main_images"]} == {"1:1"}
    assert {slot["target_aspect_ratio"] for slot in result.output["detail_images"]} == {"3:4"}
    assert "visual_skill" not in result.output["sku_images"][0]
    assert result.output["sku_images"][0]["target_aspect_ratio"] == '1:1'
    assert result.output["sku_images"][0]["generation_size"] == '2048x2048'
    saved = session.scalar(select(SkillRun))
    assert saved is not None and saved.output_json == result.output
    session.close()


def test_only_whitelisted_profiles_can_be_loaded() -> None:
    """Allowing user-selected skills or paths must break this test."""
    from app.services.ark_skill_loader import ArkSkillLoader, UnknownArkDesignProfile

    loader = ArkSkillLoader()
    assert loader.names() == (
        "xinghe-ecommerce-creative-image-ark",
        "xinghe-ecommerce-detail-ark",
    )
    with pytest.raises(UnknownArkDesignProfile):
        loader.load("../xinghe-wanneng-shengtu-3-0-ark")
    with pytest.raises(UnknownArkDesignProfile):
        loader.load("xinghe-scene-image-generator-ark")


def test_missing_asset_profile_fails_before_model_but_other_skills_do_not_load_it(
    tmp_path: Path,
) -> None:
    """Silent generic fallback or eager loading for unrelated skills must break this test."""
    from app.services.ark_skill_loader import ArkSkillResourceError
    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry

    missing_root = tmp_path / "project-copy-without-skills"
    registry = create_default_registry(project_root=missing_root)
    session = build_session(tmp_path)
    gateway = RecordingGateway(
        {
            "scenario": "general",
            "goal": "hello",
            "entities": {},
            "missing_fields": [],
            "suggested_skill": None,
        }
    )
    SkillExecutor(session, registry, gateway).execute(
        "intent_extract",
        SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
        {"text": "hello"},
    )
    assert len(gateway.requests) == 1

    gateway.requests.clear()
    with pytest.raises(ArkSkillResourceError, match="missing Ark design resource"):
        SkillExecutor(session, registry, gateway).execute(
            "product_asset_plan",
            SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
            {"product": {"name": "cup"}},
        )
    assert gateway.requests == []
    from app.domain.models import SkillRun
    assert session.scalar(select(SkillRun)) is not None  # unrelated intent run only
    assert session.query(SkillRun).filter_by(skill_name="product_asset_plan").count() == 0
    session.close()


def test_new_three_by_four_detail_plan_is_blocked_without_breaking_legacy_plan() -> None:
    """Mapping a new 3:4 target to the legacy 2:3 request must break this test."""
    from app.services.agent_image_handler import AgentImageHandler, UnsupportedImageAspectRatio

    new_plan = {
        "detail_images": [
            {
                "slot_key": "detail-1",
                "source_strategy": "generate",
                "prompt_brief": "detail",
                "reference_file_ids": [],
                "target_aspect_ratio": "3:4",
            }
        ]
    }
    with pytest.raises(UnsupportedImageAspectRatio, match="3:4"):
        AgentImageHandler._first_generatable_slot("task-1", new_plan)

    legacy_plan = {
        "detail_images": [
            {
                "slot_key": "detail-1",
                "source_strategy": "generate",
                "prompt_brief": "legacy detail",
                "reference_file_ids": [],
            }
        ]
    }
    assert AgentImageHandler._first_generatable_slot("task-1", legacy_plan)["size"] == "1024x1536"


def test_explicit_three_by_four_image_payload_is_blocked_before_validation() -> None:
    """An explicit slot payload must not bypass the unsupported-ratio guard."""
    from types import SimpleNamespace

    from app.services.agent_image_handler import AgentImageHandler, UnsupportedImageAspectRatio

    handler = AgentImageHandler(session=SimpleNamespace(), skill_registry=SimpleNamespace())
    with pytest.raises(UnsupportedImageAspectRatio, match="3:4"):
        handler.prepare_step_input(
            SimpleNamespace(id="task-1"),
            SimpleNamespace(skill_name="product_image_generate"),
            {
                "slot_key": "detail-1",
                "prompt": "detail prompt",
                "target_aspect_ratio": "3:4",
            },
        )


@pytest.mark.parametrize("malformed_ratio", [[3, 4], {"width": 3, "height": 4}])
def test_malformed_target_ratio_raises_controlled_error(malformed_ratio) -> None:
    """Unhashable payload data must not escape as an internal TypeError."""
    from app.services.agent_image_handler import UnsupportedImageAspectRatio

    with pytest.raises(UnsupportedImageAspectRatio, match="not supported"):
        from app.services.agent_image_handler import AgentImageHandler

        AgentImageHandler._ensure_supported_target_ratio(malformed_ratio)

from app.api.agent import _asset_plan_projection
from app.domain.agent_schemas import AgentState, AgentStepState


def project(slot):
    return _asset_plan_projection(AgentState(
        goal="素材规划", scenario="manufacturing", workflow_key="product_asset_workflow",
        steps=[AgentStepState(step_key="plan", skill_name="product_asset_plan", status="completed", idempotency_key="plan-v1",
                              output={"main_images": [slot], "detail_images": [], "sku_images": []})],
    ))["main_images"][0]


def base_slot():
    return {"slot_key": "main-1", "purpose": "主图", "source_strategy": "generate", "prompt_brief": "保真"}


def test_projection_exposes_only_safe_design_provenance():
    provenance = {"name": "xinghe-ecommerce-creative-image-ark", "version": "1.0.0", "content_sha256": "a" * 64}
    result = project({**base_slot(), "visual_skill": {**provenance, "private_path": "not-for-browser"}, "target_aspect_ratio": "1:1"})
    assert result.get("visual_skill") == provenance
    assert result.get("target_aspect_ratio") == "1:1"
    assert "private_path" not in str(result)


def test_old_or_malformed_metadata_does_not_break_history():
    for extra in ({}, {"visual_skill": "bad"}, {"visual_skill": {"name": "../../secret", "version": {}}}):
        result = project({**base_slot(), **extra})
        assert "visual_skill" not in result
        assert "target_aspect_ratio" not in result
        assert result["prompt_brief"] == "保真"

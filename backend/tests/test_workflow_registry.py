from __future__ import annotations

from dataclasses import FrozenInstanceError, is_dataclass

import pytest
from pydantic import ValidationError

from app.domain.agent_schemas import AgentIntent, AgentState, AgentStepState
from app.services.skill_registry import SkillRegistry, create_default_registry
from app.services.workflow_registry import (
    WorkflowDefinition,
    WorkflowStepDefinition,
    WorkflowTemplateRegistry,
    create_default_workflow_registry,
)


def test_agent_state_accepts_only_the_approved_persisted_contract() -> None:
    state = AgentState.model_validate(
        {
            "goal": "规划保温杯素材",
            "scenario": "manufacturing",
            "entities": {"product_name": "保温杯"},
            "missing_fields": [],
            "workflow_key": "product_asset_workflow",
            "steps": [],
            "next_step_index": 0,
        }
    )

    assert state.workflow_key == "product_asset_workflow"
    assert state.model_dump() == {
        "goal": "规划保温杯素材",
        "scenario": "manufacturing",
        "entities": {"product_name": "保温杯"},
        "missing_fields": [],
        "workflow_key": "product_asset_workflow",
        "steps": [],
        "next_step_index": 0,
    }

    with pytest.raises(ValidationError):
        AgentState.model_validate(
            {
                "goal": "规划保温杯素材",
                "scenario": "manufacturing",
                "entities": {},
                "missing_fields": [],
                "workflow_key": "product_asset_workflow",
                "steps": [],
                "next_step_index": 0,
                "unapproved": True,
            }
        )


def test_step_and_intent_models_validate_structured_agent_data() -> None:
    intent = AgentIntent.model_validate(
        {
            "scenario": "sourcing",
            "goal": "比较保温杯供应商",
            "entities": {"category": "保温杯"},
            "missing_fields": ["目标采购量"],
            "suggested_skill": "supplier_compare",
        }
    )
    step = AgentStepState.model_validate(
        {
            "step_key": "prepare-product-data",
            "skill_name": "product_data_prepare",
            "status": "completed",
            "input": {"text": "保温杯"},
            "output": {"product": {"name": "保温杯"}},
            "idempotency_key": "task-1:prepare-product-data:v1",
        }
    )

    assert intent.suggested_skill == "supplier_compare"
    assert step.status == "completed"


def test_default_templates_have_exact_order_and_registered_skills() -> None:
    registry = create_default_workflow_registry()
    registered = set(create_default_registry().names())
    expected = {
        "product_data_workflow": ["intent_extract", "product_data_prepare"],
        "supplier_compare_workflow": ["intent_extract", "supplier_compare"],
        "listing_prepare_workflow": ["product_data_prepare", "listing_draft_prepare"],
        "product_asset_workflow": [
            "product_data_prepare",
            "product_asset_plan",
            "product_image_generate",
        ],
        "purchase_list_workflow": ["intent_extract", "purchase_list_prepare"],
        "store_diagnosis_workflow": ["intent_extract", "store_diagnosis"],
    }

    assert set(registry.keys()) == set(expected)
    for key, skill_names in expected.items():
        workflow = registry.get(key)
        assert [step.skill_name for step in workflow.steps] == skill_names
        assert set(skill_names) <= registered
        assert len({step.step_key for step in workflow.steps}) == len(workflow.steps)

    assert registry.for_suggested_skill("product_asset_plan").key == "product_asset_workflow"
    assert registry.for_suggested_skill("made_up_skill") is None


def test_workflow_definitions_are_immutable() -> None:
    step = WorkflowStepDefinition("one", "known")
    workflow = WorkflowDefinition("example", (step,))

    assert is_dataclass(step) and is_dataclass(workflow)
    with pytest.raises(FrozenInstanceError):
        step.skill_name = "other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        workflow.key = "other"  # type: ignore[misc]


def test_registry_rejects_empty_duplicate_and_unknown_templates() -> None:
    def registry_for(*definitions: WorkflowDefinition) -> WorkflowTemplateRegistry:
        return WorkflowTemplateRegistry(definitions, skill_names={"known"})

    with pytest.raises(ValueError, match="at least one step"):
        registry_for(WorkflowDefinition("empty", ()))

    with pytest.raises(ValueError, match="duplicate step key"):
        registry_for(
            WorkflowDefinition(
                "duplicate",
                (
                    WorkflowStepDefinition("same", "known"),
                    WorkflowStepDefinition("same", "known"),
                ),
            )
        )

    with pytest.raises(ValueError, match="unregistered skill"):
        registry_for(WorkflowDefinition("unknown", (WorkflowStepDefinition("one", "nope"),)))


def test_registry_does_not_execute_or_import_unknown_suggestions() -> None:
    registry = WorkflowTemplateRegistry(
        (WorkflowDefinition("known", (WorkflowStepDefinition("one", "known"),)),),
        skill_names={"known"},
    )
    assert registry.for_suggested_skill("app.skills.made_up_skill") is None


def test_shared_skill_suggestion_is_ambiguous_instead_of_using_first_template() -> None:
    """Adding template order must not silently decide a shared-Skill route."""
    registry = WorkflowTemplateRegistry(
        (
            WorkflowDefinition(
                "first",
                (
                    WorkflowStepDefinition("shared-first", "shared"),
                    WorkflowStepDefinition("first-only", "first_only"),
                ),
            ),
            WorkflowDefinition(
                "second",
                (
                    WorkflowStepDefinition("shared-second", "shared"),
                    WorkflowStepDefinition("second-only", "second_only"),
                ),
            ),
        ),
        skill_names={"shared", "first_only", "second_only"},
    )

    assert registry.for_suggested_skill("shared") is None
    assert registry.for_suggested_skill("first_only").key == "first"
    assert create_default_workflow_registry().for_suggested_skill(
        "product_asset_plan"
    ).key == "product_asset_workflow"

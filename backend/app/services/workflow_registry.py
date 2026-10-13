from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from app.services.skill_registry import SkillRegistry, create_default_registry


@dataclass(frozen=True)
class WorkflowStepDefinition:
    step_key: str
    skill_name: str
    step_version: str = "1"


@dataclass(frozen=True)
class WorkflowDefinition:
    key: str
    steps: tuple[WorkflowStepDefinition, ...]
    title: str | None = None

    def __post_init__(self) -> None:
        # A tuple keeps the nested definition immutable even when callers use a
        # convenient list while constructing a template.
        if not isinstance(self.steps, tuple):
            object.__setattr__(self, "steps", tuple(self.steps))


class WorkflowTemplateRegistry:
    """Allow-list of persisted workflow templates.

    The registry only stores definitions supplied by the application. A model
    suggestion is looked up as a plain string and is never imported or called.
    """

    def __init__(
        self,
        workflows: Iterable[WorkflowDefinition] | None = None,
        skill_registry: SkillRegistry | Iterable[str] | None = None,
        *,
        skill_names: Iterable[str] | None = None,
        registered_skill_names: Iterable[str] | None = None,
    ) -> None:
        if skill_names is not None and registered_skill_names is not None:
            raise ValueError("provide only one registered Skill-name source")
        known_source = skill_names if skill_names is not None else registered_skill_names
        if known_source is None:
            known_source = skill_registry
        if known_source is None:
            known_source = create_default_registry()
        if isinstance(known_source, SkillRegistry):
            known_names = set(known_source.names())
        else:
            known_names = set(known_source)

        definitions = tuple(_default_workflows() if workflows is None else workflows)
        self._definitions: dict[str, WorkflowDefinition] = {}
        self._suggested_skill_map: dict[str, list[WorkflowDefinition]] = {}
        for workflow in definitions:
            self._validate(workflow, known_names)
            if workflow.key in self._definitions:
                raise ValueError(f"duplicate workflow key: {workflow.key}")
            self._definitions[workflow.key] = workflow
            for step in workflow.steps:
                candidates = self._suggested_skill_map.setdefault(step.skill_name, [])
                if workflow not in candidates:
                    candidates.append(workflow)

    @staticmethod
    def _validate(workflow: WorkflowDefinition, known_names: set[str]) -> None:
        if not workflow.key:
            raise ValueError("workflow key must not be empty")
        if not workflow.steps:
            raise ValueError(f"workflow {workflow.key} must have at least one step")
        step_keys = [step.step_key for step in workflow.steps]
        if any(not step_key for step_key in step_keys):
            raise ValueError(f"workflow {workflow.key} has an empty step key")
        if len(step_keys) != len(set(step_keys)):
            raise ValueError(f"workflow {workflow.key} has duplicate step key")
        for step in workflow.steps:
            if step.skill_name not in known_names:
                raise ValueError(
                    f"workflow {workflow.key} references unregistered skill: {step.skill_name}"
                )

    def get(self, key: str) -> WorkflowDefinition:
        try:
            return self._definitions[key]
        except KeyError as error:
            raise KeyError(f"unknown workflow: {key}") from error

    def keys(self) -> list[str]:
        return list(self._definitions)

    def values(self) -> list[WorkflowDefinition]:
        return list(self._definitions.values())

    def all(self) -> tuple[WorkflowDefinition, ...]:
        return tuple(self._definitions.values())

    def for_suggested_skill(self, suggested_skill: str | None) -> WorkflowDefinition | None:
        if not isinstance(suggested_skill, str) or not suggested_skill:
            return None
        # A model may suggest a whole workflow key, which stays unambiguous
        # even when several workflows share the same business Skill.
        workflow = self._definitions.get(suggested_skill)
        if workflow is not None:
            return workflow
        candidates = self._suggested_skill_map.get(suggested_skill, [])
        return candidates[0] if len(candidates) == 1 else None


def _default_workflows() -> tuple[WorkflowDefinition, ...]:
    return (
        WorkflowDefinition(
            "product_data_workflow",
            (
                WorkflowStepDefinition("intent-extract", "intent_extract"),
                WorkflowStepDefinition("prepare-product-data", "product_data_prepare"),
            ),
        ),
        WorkflowDefinition(
            "supplier_compare_workflow",
            (
                WorkflowStepDefinition("intent-extract", "intent_extract"),
                WorkflowStepDefinition("compare-suppliers", "supplier_compare"),
            ),
        ),
        WorkflowDefinition(
            "listing_prepare_workflow",
            (
                WorkflowStepDefinition("prepare-product-data", "product_data_prepare"),
                WorkflowStepDefinition("prepare-listing-draft", "listing_draft_prepare"),
            ),
        ),
        WorkflowDefinition(
            "product_asset_workflow",
            (
                WorkflowStepDefinition("prepare-product-data", "product_data_prepare"),
                WorkflowStepDefinition("plan-product-assets", "product_asset_plan"),
                WorkflowStepDefinition("generate-product-image", "product_image_generate"),
            ),
        ),
        WorkflowDefinition(
            "purchase_list_workflow",
            (
                WorkflowStepDefinition("intent-extract", "intent_extract"),
                WorkflowStepDefinition("prepare-purchase-list", "purchase_list_prepare"),
            ),
        ),
        WorkflowDefinition(
            "store_diagnosis_workflow",
            (
                WorkflowStepDefinition("intent-extract", "intent_extract"),
                WorkflowStepDefinition("diagnose-store", "store_diagnosis"),
            ),
        ),
    )


def create_default_workflow_registry(
    skill_registry: SkillRegistry | None = None,
) -> WorkflowTemplateRegistry:
    return WorkflowTemplateRegistry(
        _default_workflows(),
        skill_registry or create_default_registry(),
    )

### Task 2: Define persisted Agent workflow contracts and controlled templates

**Files:**
- Create: `backend/app/services/workflow_registry.py`
- Create: `backend/app/domain/agent_schemas.py`
- Modify: `backend/app/services/skill_registry.py`
- Test: `backend/tests/test_workflow_registry.py`

**Interfaces:**
- Produces: `AgentIntent`, `AgentStepState`, `AgentState`, `AgentTurnResult`, `WorkflowStepDefinition`, `WorkflowDefinition`, and `create_default_workflow_registry()`.
- Consumes: registered Skill names from `create_default_registry()`.

**Required behavior:**
- Write failing template and schema tests first.
- `AgentState` validates the approved persisted fields: goal, scenario, entities, missing_fields, workflow_key, steps, next_step_index.
- `for_suggested_skill("product_asset_plan")` returns `product_asset_workflow`.
- Unknown suggested Skills return `None` and are never dynamically imported or executed.
- Define all six approved workflows with stable, unique `step_key` values and the exact Skill ordering from the approved spec.
- Registry construction raises `ValueError` if a template is empty, repeats a step key, or names an unregistered Skill.
- Use frozen dataclasses for immutable workflow definitions and Pydantic models for persisted state.
- Run `.\.venv\Scripts\python.exe -m pytest tests\test_workflow_registry.py -q` from `backend`.

**Global constraints:**
- The model cannot invent executable Skill names.
- Do not call Ark; tests use local registries and literal fixtures.
- Do not modify unrelated APIs or frontend code.
- Do not spawn subagents or reviewers.

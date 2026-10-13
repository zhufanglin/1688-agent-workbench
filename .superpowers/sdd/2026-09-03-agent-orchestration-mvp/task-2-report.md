# Task 2 report — persisted Agent workflow contracts and controlled templates

## Status

DONE

## Modified files

- `backend/app/domain/agent_schemas.py`
- `backend/app/services/workflow_registry.py`
- `backend/app/services/skill_registry.py`
- `backend/tests/test_workflow_registry.py`

## Implementation summary

- Added strict Pydantic contracts for `AgentIntent`, `AgentStepState`, `AgentState`, and `AgentTurnResult`. `AgentState` contains exactly the seven approved persisted fields and rejects extras.
- Added frozen dataclasses for `WorkflowStepDefinition` and `WorkflowDefinition`.
- Added `WorkflowTemplateRegistry` and `create_default_workflow_registry()` with the six approved workflow keys and Skill order.
- Registry construction validates non-empty templates, unique step keys, and membership in an explicitly registered Skill-name allow-list.
- `for_suggested_skill()` is a dictionary lookup only. Unknown values, including import-shaped strings, return `None` without importing or executing anything.
- Added `SkillRegistry.has()` as a small read-only registration predicate; existing Skill execution behavior is unchanged.

## Red test evidence

After adding the new tests and before implementation, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_workflow_registry.py -q
```

Result: exit code 1; collection failed with the expected missing-module error:
`ModuleNotFoundError: No module named 'app.domain.agent_schemas'`.

No Ark client was called.

## Green verification evidence

Required focused command, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_workflow_registry.py -q
```

Result: exit code 0; `6 passed in 0.92s`.

Full backend regression suite:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Result: exit code 0; `66 passed in 23.89s`.

Syntax verification:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app
```

Result: exit code 0; no compiler output.

## Self-review and remaining concerns

- Confirmed all six templates reference only names in `create_default_registry()` and preserve the approved order.
- Confirmed duplicate workflow keys, empty templates, duplicate step keys, empty step keys, and unregistered Skills raise `ValueError`.
- Confirmed immutable workflow definitions use frozen dataclasses and nested step tuples.
- Confirmed persisted Agent state uses strict extra-field rejection and JSON-compatible Pydantic fields.
- No Git repository was initialized and no commit was created.
- Remaining design consideration: a Skill appearing in multiple templates has a deterministic first-template suggestion mapping; the explicitly required `product_asset_plan` mapping is unambiguous.

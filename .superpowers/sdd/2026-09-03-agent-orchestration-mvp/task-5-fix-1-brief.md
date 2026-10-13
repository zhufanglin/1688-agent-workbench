### Task 5 fix round 1/5

Read `task-5-brief.md`, `task-5-report.md`, `task-5-review-package.md`, and `progress.md` fully before editing.

**Important finding 1 — explicit rejection bypass:**
- `provide_information` currently routes to Mini before literal command parsing.
- Add a red test proving `拒绝执行：不要采购` rejects the uniquely scoped pending information confirmation, terminates the task per policy, preserves the reason, makes zero Mini calls, and executes zero Skills.
- Parse exact commands before action-type dispatch. Ambiguous text remains inert; ordinary non-command text may enter information extraction.

**Important finding 2 — missing structural validation:**
- Add a red test where Mini returns `{"purchase_quantity": {"unexpected": "object"}}`.
- Validate requested values against the registered workflow/Skill field schema before merge. Wrong shape/type must not modify entities, approve the confirmation, resume the task, or execute a Skill. Keep the task waiting and return a useful correction response.
- Keep prompt minimization, same-task merge, version increments for valid values, durable extraction barrier, ownership, and Task 4 idempotency invariants intact.

**Allowed files:**
- `backend/app/services/agent_orchestrator.py`
- `backend/app/services/confirmation_gate.py`
- `backend/app/repositories/confirmations.py`
- `backend/tests/test_agent_confirmations.py`
- Only if genuinely needed to consume existing schemas: relevant workflow/Skill registry file; record why in the report.

Run focused Task 5 tests, Task 4 orchestrator regression, full backend suite, and compileall. Use fakes only; no Ark; no subagents. Append red/green evidence to `task-5-report.md`.

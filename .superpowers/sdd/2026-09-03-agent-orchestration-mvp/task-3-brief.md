### Task 3: Execute multiple Skills inside one existing task

**Files:**
- Modify: `backend/app/services/skill_registry.py`
- Modify: `backend/app/repositories/tasks.py`
- Test: `backend/tests/test_skills.py`
- Test: `backend/tests/test_pilot_workflow.py`

**Interfaces:**
- Produces: `SkillExecutor.execute_in_task(skill_name: str, context: SkillContext, payload: dict, *, task: Task, task_run: TaskRun) -> SkillRunResult`.
- Preserves: existing `SkillExecutor.execute(...)` as the standalone compatibility wrapper.

**Required behavior:**
- Write a failing test that executes two fake text Skills against one pre-created task and one task run.
- Both results must reference the same task; database contains one Task and two SkillRun rows.
- `execute_in_task` validates input, creates one SkillRun, calls the model, validates structured output, and records success/failure.
- `execute_in_task` must not finish the parent TaskRun while later workflow steps may remain.
- Existing standalone `execute()` creates its own Task/TaskRun, delegates to `execute_in_task`, and then completes/fails that standalone run compatibly.
- Dedicated non-text handlers remain rejected from the text execution path.
- Run `.\.venv\Scripts\python.exe -m pytest tests\test_skills.py tests\test_pilot_workflow.py -q` from `backend`, then the full backend suite.

**Global constraints:**
- Do not call Ark; use the existing fake model gateway.
- Do not change workflow keys or Skill names from Task 2.
- Do not add frontend or API behavior in this task.
- Do not spawn subagents or reviewers.

### Task 9: Add end-to-end recovery, audit, and usage verification

Files: modify `backend/app/services/recovery.py`, `backend/app/services/usage_service.py`, `backend/app/api/usage.py`; test `backend/tests/test_security_and_recovery.py`, `backend/tests/test_usage.py`; create `backend/tests/test_agent_end_to_end.py`.

**Required behavior:**
- TDD restart recovery: one completed step never repeats; an interrupted safe text step resumes after a fresh app/session.
- Persisted `possibly_billed` remains `needs_attention`; recovery does not call image provider.
- Every recovery decision writes audit event with actor/action/type.
- Complete a fake Agent task and prove ModelCall records have task_run_id/skill_run_id; image usage is grouped by task; confirmation decisions have audit rows.
- Add task/Skill grouping to usage response without changing invoice semantics. Missing price snapshot remains `estimated_cost=0` and retains existing non-invoice indicator.
- Preserve user scoping and no automatic paid/action replay.
- Run focused recovery/usage/e2e tests, full backend suite, compileall. Fakes only—no Ark/provider calls.

No frontend/API feature expansion other than safe usage serialization. No subagents. Append evidence to `task-9-report.md`.

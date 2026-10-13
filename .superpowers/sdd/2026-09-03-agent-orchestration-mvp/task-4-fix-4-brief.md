### Task 4 fix round 4/5: close delayed-ordinal concurrency race

Read fully before editing:
- `task-4-brief.md`
- `task-4-report.md`
- `task-4-fix-3-review-package.md`
- `progress.md`

**One open finding:**
- Two requests can both miss `find_open_intent_attempt`; the first can finish before the delayed request calculates its ordinal. The delayed request then sees terminal ordinal 1, chooses ordinal 2, and creates a second Task plus a second Mini call. The reviewer reproduced `2 Tasks / 2 Mini calls`.

**Required correction:**
- Follow TDD and first add an adversarial regression test for that exact schedule.
- Capture the existing-open decision and the next terminal-attempt ordinal in the initial admission snapshot. Do not rescan terminal attempts when later constructing the deterministic provisional Task ID.
- Both requests that initially observed no attempt must retain ordinal 1 and converge through deterministic-PK conflict reuse even if one finishes before the other proceeds.
- A genuinely sequential same-text request whose initial admission occurs after the prior attempt is terminal must still receive ordinal 2.
- Keep the already-correct identity-first evidence uniqueness logic unchanged.
- Preserve no-schema-migration, ownership, crash barrier, no-replay, and audit behavior.

**Allowed files:**
- `backend/app/services/agent_orchestrator.py`
- `backend/app/repositories/tasks.py`
- `backend/tests/test_agent_orchestrator.py`

**Verification:**
- Run the new adversarial test repeatedly.
- Run the full orchestrator test file.
- Run the entire backend suite and compileall.
- Use fakes only; never call Ark.
- Do not spawn subagents or reviewers.

Append red/green evidence and results to `task-4-report.md`.

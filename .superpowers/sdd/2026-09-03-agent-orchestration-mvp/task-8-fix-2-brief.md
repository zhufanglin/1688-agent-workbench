### Task 8 fix round 2/5

Read Task8 briefs/reports/review findings, Task7 final safe Agent/confirmation contract, and progress.

One Critical finding remains: `ConfirmationCard` receives a safe confirmation without `task_id`, but `approveAndResumeAgentTask` resumes `confirmation.task_id`, yielding `/api/tasks/undefined/resume`.

TDD:
- Replace fabricated confirmation `task_id` fixtures with an actual Agent-shaped confirmation plus active task state.
- Approval must call approve using opaque confirmation ID, then call resume with `activeTask.id` only when that ID exists.
- If no active task ID is available, do not call resume; refresh authoritative history and display a safe error/clarification instead.
- Preserve the already-correct guaranteed refresh after resume failure and all other Task8 fixes.

Allowed frontend files/tests/report only. Run npm test/build; no backend or real calls/subagents. Append evidence.

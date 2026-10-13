### Task 7 fix round 1/5

Read `task-7-brief.md`, `task-7-report.md`, `task-7-review-package.md`, reviewer findings, and `progress.md` first.

**Important 1 — taskless Agent turns disappear:**
- Add red API tests for a vague message while one consequential confirmation is pending and for failed information extraction.
- Every accepted Agent message must return and persist a structured assistant message, even when `AgentTurnResult.task is None`.
- It must preserve the matching current user/conversation pending confirmation context if exactly one exists; never attach an arbitrary or foreign context.

**Important 2 — raw errors leak:**
- Add a red probe/test that injects an error containing a fake secret and internal hostname.
- Agent API responses must expose only a safe stable error code/message, never `error_json`, raw exception text, provider IDs, hosts, request snippets, or trace information. Keep detailed persistence unchanged for audit/recovery.

**Allowed files:** Task 7 API/schema/test files plus only the repository/query support needed for scoped pending context. Do not change frontend or unrelated legacy API contract without recording why.

Run focused, related regressions, full backend suite, and compileall. Fakes only; no Ark/subagents. Append evidence to `task-7-report.md`.

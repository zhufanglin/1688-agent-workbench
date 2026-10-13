### Task 7: Expose Agent turns and resume through user-scoped APIs

**Files:** create `backend/app/api/agent.py`; modify `backend/app/main.py`, `backend/app/api/conversations.py`, `backend/app/api/tasks.py`, `backend/app/domain/agent_schemas.py`; test `backend/tests/test_agent_api.py`.

**Required behavior:**
- TDD API contract first. `POST /api/conversations/{conversation_id}/agent/messages` returns exactly the documented top-level fields: `user`, `assistant`, `task`, `current_step`, `confirmation`, `actions`.
- Cover pending information, pending consequential/image confirmation, completed task, unknown intent, foreign conversation, and foreign task.
- Persist the user message before orchestration. Persist a structured assistant message with `content.type`, `text`, `task_id`, `task_status`, `step`, `structured`, and optional `confirmation`.
- `POST /api/tasks/{task_id}/resume` is current-user scoped. Allow only `queued`, `needs_attention`, or `interrupted`; return 409 for `waiting_confirmation`, 404 for foreign/missing tasks.
- Resume only through `AgentOrchestrator.resume` so all idempotency/possibly_billed rules remain authoritative.
- Register routes in `create_app()` without changing legacy `/messages` behavior used by ordinary chat/model comparison.
- Validation failures use clear 4xx responses and never leak another user's resource existence.
- Run focused API tests, backend regressions/full suite, compileall. Use dependency fakes; no Ark/paid calls.

Do not implement frontend, recovery/usage changes, or spawn subagents. Append red/green evidence to `task-7-report.md`.

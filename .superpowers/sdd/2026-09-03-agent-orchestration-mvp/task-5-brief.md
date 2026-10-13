### Task 5: Support missing fields and explicit confirmation commands in chat

**Files:**
- Modify: `backend/app/services/agent_orchestrator.py`
- Modify: `backend/app/services/confirmation_gate.py`
- Modify: `backend/app/repositories/confirmations.py`
- Test: `backend/tests/test_agent_confirmations.py`
- Test: `backend/tests/test_confirmations.py`

**Interfaces:**
- Produces: `parse_confirmation_command(content: str) -> Literal["approve", "reject"] | None` plus rejection reason extraction.
- Produces: `AgentOrchestrator.handle_pending_turn(...)` for one current conversation task.
- Consumes: exact commands `确认执行` and `拒绝执行：<reason>`.

**Required behavior:**
- Follow TDD: first add literal command-safety tests and observe failure.
- `确认执行` returns approval; `拒绝执行：价格太高` returns rejection and the reason.
- `好的`, `继续看看`, and `模型建议确认执行` must not resolve a confirmation.
- Normalize surrounding whitespace only. Semantic similarity, model output, and acknowledgements never count as approval.
- Zero or multiple pending confirmations return a clarification response and resolve nothing.
- Derive the resolution idempotency key from user message ID plus confirmation ID.
- For a task waiting on fields, call Mini with only the required field names and the current user text; validate structured values and merge them into the same task's `agent_state.entities`.
- Update the existing confirmation and increment its version. Resume the original step only after all `missing_fields` are filled; do not create a second task.
- Test the concrete case: waiting for `purchase_quantity`, user says `采购 500 件`, the same task receives `500`, confirmation version increments, and execution resumes.
- Run focused tests from `backend`: `.\.venv\Scripts\python.exe -m pytest tests\test_agent_confirmations.py tests\test_confirmations.py -q`, then run the full backend suite.

**Global constraints:**
- Current-user ownership and conversation scoping from Tasks 1–4 must remain intact.
- Only literal backend parsing can approve or reject. The model can never approve, reject, or select a confirmation on the user's behalf.
- Never resolve when the target confirmation is ambiguous.
- Preserve orchestrator crash/idempotency barriers and evidence rules from Task 4.
- Use fakes; do not call Ark or any paid API.
- Do not add HTTP routes or frontend UI in this task.
- Do not implement paid image execution yet.
- Do not spawn subagents or reviewers.

**Handoff:**
- Append implementation notes, red/green test evidence, and full-suite results to `.superpowers/sdd/2026-09-03-agent-orchestration-mvp/task-5-report.md`.

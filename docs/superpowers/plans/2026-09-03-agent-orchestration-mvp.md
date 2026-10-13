# 1688 Agent Orchestration MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the existing Agent chat into a persisted, resumable workflow that selects registered business Skills automatically, pauses before paid or consequential actions, and resumes only from explicit user input or approval.

**Architecture:** Add a deterministic `AgentOrchestrator` between the conversation API and the existing model, Skill, confirmation, task, and image services. The model may extract intent and fields, but workflow selection, allowed Skills, risk gates, state transitions, idempotency, and ownership checks remain backend code. Persist the MVP workflow plan inside `Task.input_json.agent_state`; retain `TaskRun`, `SkillRun`, `ConfirmationRequest`, `ModelCall`, and `ImageCall` as audit records.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, SQLite, OpenAI-compatible Volcengine Ark SDK, React, Vite, Node test runner.

**Spec:** `docs/superpowers/specs/2026-09-03-agent-orchestration-design.md`

## Global Constraints

- Models: Mini `doubao-seed-2-0-mini-260428`, Lite `doubao-seed-2-0-lite-260428`, Pro `doubao-seed-2-1-pro-260628`, image `doubao-seedream-5-0-260128`.
- The model cannot approve actions, lower risk, invent executable Skill names, or execute arbitrary code/network requests.
- Paid image generation, final adoption, publishing, supplier contact, purchase submission, payment, destructive changes, and account/store changes require a backend confirmation gate.
- Typed approval is accepted only as exact `确认执行` when the current conversation has exactly one pending confirmation; typed rejection is `拒绝执行：<reason>`.
- Completed or potentially billed steps must not be replayed automatically.
- All task, confirmation, image, and file operations must be scoped to `request.state.user_id`; unauthorized objects return 404.
- Real publishing, supplier messaging, purchasing, payment, and store mutation remain handoff-only in this MVP.
- Automated tests use fakes and must not call Ark or incur model/image charges.
- The workspace is not currently a Git repository, so each task ends with a verified checkpoint instead of a commit. If Git is initialized later, commit each checkpoint separately.

---

### Task 1: Enforce user ownership at every task, confirmation, and image boundary

**Files:**
- Modify: `backend/app/api/tasks.py`
- Modify: `backend/app/api/confirmations.py`
- Modify: `backend/app/api/images.py`
- Modify: `backend/app/repositories/tasks.py`
- Modify: `backend/app/repositories/confirmations.py`
- Test: `backend/tests/test_security_and_recovery.py`
- Test: `backend/tests/test_confirmations.py`
- Test: `backend/tests/test_images.py`

**Interfaces:**
- Consumes: `request.state.user_id`, `Task.user_id`, `ConfirmationRequest.task_id`, `ImageCall.task_id`.
- Produces: `TaskRepository.get_for_user(task_id: str, user_id: str) -> Task | None`; `ConfirmationRepository.get_for_user(confirmation_id: str, user_id: str, *, for_update: bool = False) -> ConfirmationRequest | None`; image ownership helper `get_image_for_user(session, image_call_id: str, user_id: str) -> ImageCall | None`.

- [ ] **Step 1: Write failing ownership tests**

Add API tests that create a `pilot` object and an `other-user` object, then prove the other user cannot list, read, retry, resume, approve, reject, update, accept, or reject the first user's records. Literal expectations:

```python
assert foreign_detail.status_code == 404
assert foreign_retry.status_code == 404
assert foreign_approve.status_code == 404
assert foreign_image_accept.status_code == 404
```

- [ ] **Step 2: Run the ownership tests and verify the current leak**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_security_and_recovery.py tests\test_confirmations.py tests\test_images.py -q
```

Expected: at least one new test fails because current task/confirmation/image lookups use unscoped `session.get()` or unfiltered list queries.

- [ ] **Step 3: Add repository ownership lookups**

Implement literal ownership predicates:

```python
select(Task).where(Task.id == task_id, Task.user_id == user_id)
```

For confirmations and images, join through `Task` and apply `Task.user_id == user_id`. Use `with_for_update()` only when the caller resolves a confirmation.

- [ ] **Step 4: Route every affected API through scoped lookups**

List endpoints filter by user. Detail and mutation endpoints return 404 when the scoped lookup returns `None`. Pass `user_id` into `ConfirmationGate` so its internal resolution cannot bypass API ownership.

- [ ] **Step 5: Run the focused tests**

Run the Step 2 command. Expected: all focused tests pass with zero unauthorized mutations.

---

### Task 2: Define persisted Agent workflow contracts and controlled templates

**Files:**
- Create: `backend/app/services/workflow_registry.py`
- Create: `backend/app/domain/agent_schemas.py`
- Modify: `backend/app/services/skill_registry.py`
- Test: `backend/tests/test_workflow_registry.py`

**Interfaces:**
- Produces: `AgentIntent`, `AgentStepState`, `AgentState`, `AgentTurnResult`, `WorkflowStepDefinition`, `WorkflowDefinition`, and `create_default_workflow_registry()`.
- Consumes: registered Skill names from `create_default_registry()`.

- [ ] **Step 1: Write failing template and schema tests**

Cover these contracts with literal fixtures:

```python
state = AgentState.model_validate({
    "goal": "规划保温杯素材",
    "scenario": "manufacturing",
    "entities": {"product_name": "保温杯"},
    "missing_fields": [],
    "workflow_key": "product_asset_workflow",
    "steps": [],
    "next_step_index": 0,
})
assert state.workflow_key == "product_asset_workflow"
assert registry.for_suggested_skill("product_asset_plan").key == "product_asset_workflow"
assert registry.for_suggested_skill("made_up_skill") is None
```

Also assert each workflow references only a Skill present in the default Skill registry.

- [ ] **Step 2: Run the new tests and verify missing modules fail**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_workflow_registry.py -q
```

Expected: import failure for the new schema or registry.

- [ ] **Step 3: Implement immutable workflow definitions**

Use frozen dataclasses for definitions and Pydantic models for persisted state. Define the six workflow keys and exact Skill order from the approved spec. `for_suggested_skill()` returns `None` for unknown names and never dynamically imports model-provided text.

- [ ] **Step 4: Add deterministic workflow validation**

At registry creation, raise `ValueError` if a template references an unregistered Skill, repeats a `step_key`, or has no steps. Do not silently discard invalid definitions.

- [ ] **Step 5: Run focused tests**

Run the Step 2 command. Expected: all workflow registry tests pass.

---

### Task 3: Execute multiple Skills inside one existing task

**Files:**
- Modify: `backend/app/services/skill_registry.py`
- Modify: `backend/app/repositories/tasks.py`
- Test: `backend/tests/test_skills.py`
- Test: `backend/tests/test_pilot_workflow.py`

**Interfaces:**
- Produces: `SkillExecutor.execute_in_task(skill_name: str, context: SkillContext, payload: dict, *, task: Task, task_run: TaskRun) -> SkillRunResult`.
- Preserves: existing `SkillExecutor.execute(...)` as the standalone compatibility wrapper.

- [ ] **Step 1: Write a failing same-task execution test**

Execute two fake text Skills against one pre-created task and one task run. Assert:

```python
assert first.task_id == task.id
assert second.task_id == task.id
assert session.scalar(select(func.count(Task.id))) == 1
assert session.scalar(select(func.count(SkillRun.id))) == 2
```

- [ ] **Step 2: Run the focused test and verify the duplicate-task behavior**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_skills.py tests\test_pilot_workflow.py -q
```

Expected: the new test fails because only standalone `execute()` exists.

- [ ] **Step 3: Extract the existing execution body into `execute_in_task`**

The method validates input, creates one `SkillRun`, calls the model, validates structured output, records success/failure, and does not finish the parent `TaskRun` while later workflow steps remain.

- [ ] **Step 4: Keep standalone execution backward compatible**

`execute()` creates its own `Task` and `TaskRun`, delegates to `execute_in_task`, then completes that run. Existing explicit-Skill tests must remain unchanged.

- [ ] **Step 5: Run focused tests**

Run the Step 2 command. Expected: one task, two Skill runs, and all existing Skill tests pass.

---

### Task 4: Build the deterministic Agent orchestrator and intent route

**Files:**
- Create: `backend/app/services/agent_orchestrator.py`
- Modify: `backend/app/skills/intent_extract.py`
- Modify: `backend/app/repositories/tasks.py`
- Test: `backend/tests/test_agent_orchestrator.py`

**Interfaces:**
- Produces: `AgentOrchestrator.handle_message(conversation_id: str, user_id: str, content: str, model_mode: ModelMode, reasoning_effort: ReasoningEffort) -> AgentTurnResult`.
- Produces: `AgentOrchestrator.resume(task_id: str, user_id: str) -> AgentTurnResult`.
- Consumes: `ModelGateway`, `SkillExecutor`, `WorkflowTemplateRegistry`, `ConfirmationGate`, and conversation/task repositories.

- [ ] **Step 1: Write failing orchestration tests**

Use a fake intent output and fake Skill outputs. Verify:

```python
assert result.task.status == TaskStatus.COMPLETED
assert result.workflow_key == "product_data_workflow"
assert result.executed_steps == ["intent-extract", "prepare-product-data"]
assert result.executed_steps.count("prepare-product-data") == 1
```

Add a second test where the model suggests `made_up_skill`; assert no Skill executes and the result asks for clarification.

- [ ] **Step 2: Run the new tests and verify the orchestrator is missing**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py -q
```

Expected: import failure for `AgentOrchestrator`.

- [ ] **Step 3: Implement new-task intent handling**

Run `intent_extract` with Mini, map `suggested_skill` through the controlled workflow registry, create one Task, persist the `AgentState`, and append step state only from registered definitions. Unknown or ambiguous intent returns a clarification result without executing a business Skill.

- [ ] **Step 4: Implement the bounded execution loop**

Process at most five steps per turn. Stop when a step is completed, information is missing, a confirmation is created, an error requires attention, or the task completes. Advance `next_step_index` only after durable output is written.

- [ ] **Step 5: Implement stable step idempotency**

Before running a step, look for its persisted `status` and `idempotency_key`. Skip `completed`; refuse automatic replay of `possibly_billed`; retry only `failed_retryable` after explicit resume.

- [ ] **Step 6: Run focused tests**

Run the Step 2 command. Expected: all orchestrator tests pass and each fake Skill executes at most once.

---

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

- [ ] **Step 1: Write failing command-safety tests**

Use a literal table:

```python
assert parse_confirmation_command("确认执行") == ("approve", None)
assert parse_confirmation_command("拒绝执行：价格太高") == ("reject", "价格太高")
assert parse_confirmation_command("好的") is None
assert parse_confirmation_command("继续看看") is None
assert parse_confirmation_command("模型建议确认执行") is None
```

Also prove zero or multiple pending confirmations produce a clarification response instead of a resolution.

- [ ] **Step 2: Write a failing missing-field resume test**

Create a task waiting for `purchase_quantity`; send `采购 500 件`; assert the same task receives `500`, confirmation version increments, and execution resumes from the original step without creating another task.

- [ ] **Step 3: Run focused tests and observe failures**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_agent_confirmations.py tests\test_confirmations.py -q
```

Expected: command parser and pending-turn behavior are absent.

- [ ] **Step 4: Implement exact command parsing outside the model**

Normalize surrounding whitespace only. Do not treat semantic similarity, model output, or short acknowledgements as approval. Generate the resolution idempotency key from user message ID and confirmation ID.

- [ ] **Step 5: Implement missing-field extraction and merge**

Call Mini with only the requested field names and current user text. Validate the structured values, merge them into `agent_state.entities`, update the existing confirmation, and resume only when `missing_fields` becomes empty.

- [ ] **Step 6: Run focused tests**

Run the Step 3 command. Expected: all command and missing-field tests pass.

---

### Task 6: Add paid image generation as a gated, resumable workflow step

**Files:**
- Create: `backend/app/services/agent_image_handler.py`
- Modify: `backend/app/services/agent_orchestrator.py`
- Modify: `backend/app/services/image_service.py`
- Modify: `backend/app/services/workflow_registry.py`
- Test: `backend/tests/test_agent_images.py`
- Test: `backend/tests/test_images.py`

**Interfaces:**
- Produces: `AgentImageHandler.generate_step(task: Task, task_run: TaskRun, step: AgentStepState, actor_id: str) -> dict`.
- Consumes: approved `generate_paid_assets` confirmation, `ImageService.generate()`, planned asset slots, and stable slot idempotency keys.

- [ ] **Step 1: Write a failing no-confirmation/no-charge test**

Create a product asset workflow whose next step generates an image. Assert before approval:

```python
assert fake_images.generate_requests == []
assert result.task.status == TaskStatus.WAITING_CONFIRMATION
assert result.confirmation.action_type == "generate_paid_assets"
```

- [ ] **Step 2: Write a failing approved-generation test**

Approve the confirmation, resume once, and assert exactly one image request, one `ImageCall`, `accepted is False`, and the step is completed. Resume again and assert request count remains one.

- [ ] **Step 3: Write a failing potentially-billed test**

Simulate a model response followed by local persistence failure. Assert the step becomes `possibly_billed`, task becomes `needs_attention`, and automatic resume does not call the image client again.

- [ ] **Step 4: Run focused image tests and verify failures**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_agent_images.py tests\test_images.py -q
```

Expected: gated handler and idempotent resume behavior are missing.

- [ ] **Step 5: Implement the dedicated image handler**

Reject calls without an approved matching confirmation. Generate one slot at a time, persist the `ImageCall` identifier in the step output, and leave `accepted=False`/`review_status="pending"`. Do not auto-accept.

- [ ] **Step 6: Implement cost-safe failure states**

Differentiate failures before the external call from failures after a response. Only the former may be retried automatically under existing transient-error rules.

- [ ] **Step 7: Run focused tests**

Run the Step 4 command. Expected: all image workflow tests pass with one external fake call.

---

### Task 7: Expose Agent turns and resume through user-scoped APIs

**Files:**
- Create: `backend/app/api/agent.py`
- Modify: `backend/app/main.py`
- Modify: `backend/app/api/conversations.py`
- Modify: `backend/app/api/tasks.py`
- Modify: `backend/app/domain/agent_schemas.py`
- Test: `backend/tests/test_agent_api.py`

**Interfaces:**
- Produces: `POST /api/conversations/{conversation_id}/agent/messages`.
- Produces: `POST /api/tasks/{task_id}/resume`.
- Produces response fields `user`, `assistant`, `task`, `current_step`, `confirmation`, `actions`.

- [ ] **Step 1: Write failing API contract tests**

Post an Agent message and assert status 200 plus the literal top-level response keys. Add tests for pending information, pending confirmation, completed task, unknown intent, foreign conversation, and foreign task.

- [ ] **Step 2: Run API tests and verify 404 routes**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_agent_api.py -q
```

Expected: routes are not registered.

- [ ] **Step 3: Implement the Agent message route**

Save the user message before orchestration. Serialize the resulting state into an assistant message with `content.type`, `text`, `task_id`, `task_status`, `step`, `structured`, and optional `confirmation`.

- [ ] **Step 4: Implement user-scoped resume**

Allow only `queued`, `needs_attention`, or `interrupted`. Return 409 for `waiting_confirmation`; return 404 for foreign tasks. Resume uses the same orchestrator and idempotency checks as chat.

- [ ] **Step 5: Register routes and retain ordinary chat compatibility**

Do not change `/messages` behavior used by model comparison and legacy tests. Register `/api` router paths in `create_app()`.

- [ ] **Step 6: Run focused and complete backend tests**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_agent_api.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: Agent API tests and the full backend suite pass.

---

### Task 8: Connect the React Agent workbench to orchestrated turns

**Files:**
- Modify: `src/services/apiClient.js`
- Modify: `src/hooks/useAgentConversation.js`
- Modify: `src/components/agent/AgentWorkbench.jsx`
- Modify: `src/components/agent/MessageTimeline.jsx`
- Modify: `src/components/agent/ConfirmationCard.jsx`
- Modify: `src/components/agent/ImageAssetBoard.jsx`
- Modify: `src/styles.css`
- Test: `tests/apiClient.test.mjs`
- Create: `tests/agentConversationState.test.mjs`
- Create: `tests/agentMessageRendering.test.mjs`

**Interfaces:**
- Produces: `apiClient.sendAgentMessage(conversationId, payload)` and `apiClient.resumeTask(taskId)`.
- Produces: hook state `activeTask`, `currentStep`, `pendingConfirmation`, `agentActions`.
- Consumes: Agent API response from Task 7.

- [ ] **Step 1: Write failing API client tests**

Assert `sendAgentMessage` calls `/api/conversations/{id}/agent/messages` with POST JSON and `resumeTask` calls `/api/tasks/{id}/resume`.

- [ ] **Step 2: Write failing pure state-reducer tests**

Extract a pure `reduceAgentTurn(state, response)` function. Cover `running`, `waiting_confirmation`, `needs_attention`, and `completed` with literal expected state objects.

- [ ] **Step 3: Run frontend tests and verify missing functions**

Run:

```powershell
npm test
```

Expected: new API/reducer/rendering tests fail because orchestration support is absent.

- [ ] **Step 4: Add client and hook integration**

Change only Agent Workbench sending to the Agent endpoint. Preserve history loading, model comparison, voice transcription, and normal message rendering. Refresh conversation history after every turn.

- [ ] **Step 5: Render structured Agent status cards**

Render six explicit types: `status`, `question`, `result`, `confirmation`, `error`, `handoff`. Unknown structured types fall back to escaped text; do not render model HTML.

- [ ] **Step 6: Wire confirmation and information actions**

The card uses one primary `批准并继续` button, `修改信息`, and `拒绝`. After an approval response, call `resumeTask()`; never optimistically mark an action complete before the server responds.

- [ ] **Step 7: Keep the composer visible and responsive**

Maintain the current centered empty state and sticky composer. On mobile, default navigation closed and keep the task/confirmation status above the composer without forcing a page scroll to find the input.

- [ ] **Step 8: Run frontend tests and build**

Run:

```powershell
npm test
npm run build
```

Expected: all frontend tests pass and Vite build exits 0.

---

### Task 9: Add end-to-end recovery, audit, and usage verification

**Files:**
- Modify: `backend/app/services/recovery.py`
- Modify: `backend/app/services/usage_service.py`
- Modify: `backend/app/api/usage.py`
- Test: `backend/tests/test_security_and_recovery.py`
- Test: `backend/tests/test_usage.py`
- Create: `backend/tests/test_agent_end_to_end.py`

**Interfaces:**
- Consumes: persisted `agent_state`, step idempotency keys, `ModelCall`, `ImageCall`, `ConfirmationRequest`, and `AuditLog`.
- Produces: recovery result that distinguishes safe retry from `possibly_billed`; usage grouping by task and Skill without changing invoice semantics.

- [ ] **Step 1: Write a failing restart/recovery test**

Persist a workflow after one completed step and one interrupted safe step, construct a fresh app/session, resume, and assert the first step is not repeated while the second completes.

- [ ] **Step 2: Write a failing billed-step recovery test**

Persist `possibly_billed`, restart, and assert the task remains `needs_attention` and no image call occurs.

- [ ] **Step 3: Write failing usage/audit assertions**

Complete a fake Agent task and assert model calls retain `task_run_id`/`skill_run_id`, image usage is grouped under the task, and confirmation decisions create audit rows with actor and action type.

- [ ] **Step 4: Run focused tests and verify current recovery gap**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_agent_end_to_end.py tests\test_security_and_recovery.py tests\test_usage.py -q
```

Expected: current recovery does not understand Agent step state.

- [ ] **Step 5: Extend recovery without replaying paid actions**

Convert interrupted safe text steps to retryable state. Preserve completed and possibly billed steps. Add an audit event for every recovery decision.

- [ ] **Step 6: Add task/Skill usage grouping**

Extend existing usage serialization without claiming invoice totals. Missing price snapshots continue to produce `estimated_cost=0` with the existing non-invoice flag.

- [ ] **Step 7: Run focused tests**

Run the Step 4 command. Expected: recovery, usage, and audit tests pass.

---

### Task 10: Verify the complete client workflow without crossing manual boundaries

**Files:**
- Test: `backend/tests/test_agent_end_to_end.py`
- Verify: existing frontend and backend suites
- Verify: local client at `http://127.0.0.1:8131/#/agent`

**Interfaces:**
- Consumes all earlier tasks.
- Produces a release checklist with test counts, local health status, one controlled real-text result, and one manually authorized image result.

- [ ] **Step 1: Add the complete fake-service acceptance test**

Exercise this exact sequence:

```text
规划保温杯1688商品素材
→ 缺少商品信息
→ 用户补充商品名称和卖点
→ 生成6主图/8详情图/SKU素材规划
→ 请求 generate_paid_assets 确认
→ 确认执行
→ 生成一张未采用图片
→ 请求 accept_final_asset 确认
```

Assert no fake image generation occurs before the first confirmation and no adoption occurs before the second confirmation.

- [ ] **Step 2: Run all automated verification**

Run:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
cd ..
npm test
npm run build
```

Expected: zero failed tests and build exit 0.

- [ ] **Step 3: Restart the local server and check health**

Start the built app on `127.0.0.1:8131`, then call `/api/health`. Expected status 200 with database `ok`.

- [ ] **Step 4: Perform browser verification with fake or already-recorded data**

Verify history, composer visibility, status cards, pending confirmation, refresh recovery, rejection, model selector, and mobile sidebar behavior. Confirm browser console contains no errors.

- [ ] **Step 5: Ask before any additional paid live call**

Automated verification must not call Ark. If a fresh real text or image call is desired after implementation, state the exact number and type of calls and obtain the user's approval immediately before calling.

- [ ] **Step 6: Record final limitations**

State explicitly that real 1688 publishing, supplier contact, purchasing, payment, and store mutation are handoff-only until official adapters and credentials are separately implemented.

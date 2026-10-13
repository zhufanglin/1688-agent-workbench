# 1688 Agent Production Gap Closure Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Evolve the local internal trial into a trustworthy pilot with real model execution, real input materials, clear demo boundaries, and approval-gated external integrations.

**Architecture:** Keep FastAPI as the API and static-page host, React as the client, and the controlled Agent orchestration/confirmation path as the only workflow executor. First make every on-screen result traceable to durable backend data; then add external 1688 access behind an OAuth adapter and the existing confirmation gate.

**Tech Stack:** React 18, Vite, FastAPI, SQLAlchemy, SQLite for pilot storage, Volcengine Ark/Doubao, Seedream, pytest, node:test.

**Spec:** `HANDOFF.md`, `verification/AGENT_PILOT_CHECKLIST.md`, and this 2026-09-07 gap audit.

## Global Constraints

- Do not expose API keys, OAuth tokens, cookies, supplier contacts, or uploaded source data to the client, logs, or model prompts.
- External write actions must remain blocked until a versioned approval is completed through the confirmation API.
- Preserve idempotency and audit linkage from task through task run, skill run, and model/image usage records.
- Treat current manufacturing, sourcing, listing, and connections mock pages as demos until they read server data.
- Use the configured `ARK_*` variables for new deployment documentation; do not add new OpenAI runtime configuration.

---

### Task 1: Establish one truthful pilot experience

**Files:**
- Modify: `src/components/Shell.jsx`, `src/pages/Dashboard.jsx`, `src/data/dashboardModel.js`, `src/pages/TaskDetail.jsx`
- Modify: `src/data/mockData.js`, `src/components/UI.jsx`
- Test: `tests/dashboardModel.test.mjs`, `tests/dashboardLayout.test.mjs`, `tests/agentConversationState.test.mjs`

**Interfaces:**
- Consumes: `GET /api/tasks`, `GET /api/confirmations?status=pending`, durable task statuses.
- Produces: dashboard and task detail views that distinguish real data, empty states, and demonstration-only screens.

- [ ] **Step 1: Write failing tests for an empty real task list and a non-empty real task list.**

```js
assert.equal(buildDashboardModel({ tasks: [], confirmations: [], scene: 'sourcing', profile, now }).total, 0);
assert.equal(buildDashboardModel({ tasks: [{ id: 'task-1', status: 'completed' }], confirmations: [], scene: 'sourcing', profile, now }).total, 1);
```

- [ ] **Step 2: Run the dashboard tests and confirm the current mock fallback fails the new assertions.**

Run: `node --test tests/dashboardModel.test.mjs tests/dashboardLayout.test.mjs`

- [ ] **Step 3: Remove business-metric fallback to `mockData` from real dashboard paths; retain mock data only in pages marked with `DemoDataBanner`.**

- [ ] **Step 4: Add a compact source label near every aggregate: `实时试用数据` or `演示数据`.**

- [ ] **Step 5: Run the dashboard tests and production build.**

Run: `node --test tests/dashboardModel.test.mjs tests/dashboardLayout.test.mjs && npm run build`

### Task 2: Bind uploaded files to Agent skills

**Files:**
- Modify: `src/pages/CreateTask.jsx`, `src/services/apiClient.js`
- Modify: `backend/app/domain/agent_schemas.py`, `backend/app/api/agent.py`, `backend/app/services/agent_orchestrator.py`
- Create: `backend/app/services/input_material_service.py`
- Test: `tests/uploadAdapter.test.mjs`, `tests/agentModel.test.mjs`, `backend/tests/test_agent_api.py`, `backend/tests/test_files.py`

**Interfaces:**
- Consumes: stored file IDs from `POST /api/files`.
- Produces: an Agent message payload with `file_ids`, a server-side material manifest, and skill context that can read only approved task files.

- [ ] **Step 1: Write a failing backend API test that sends `file_ids` with an Agent message and expects them persisted on the resulting task input.**

```python
response = client.post(f"/api/conversations/{conversation_id}/agent/messages", json={
    "content": "整理商品资料", "model_mode": "manual-luna", "reasoning_effort": "low", "file_ids": [file_id]
})
assert response.status_code == 200
assert response.json()["task"]["id"]
```

- [ ] **Step 2: Run the focused API test and confirm it fails because `file_ids` is not currently accepted.**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_agent_api.py -q`

- [ ] **Step 3: Add allow-listed file ownership validation and a material manifest; pass structured extracted text/metadata to the selected skill rather than only file names.**

- [ ] **Step 4: Update task creation to submit actual ready file IDs and render the bound inputs in task details.**

- [ ] **Step 5: Run focused backend/frontend tests.**

Run: `node --test tests/uploadAdapter.test.mjs tests/agentModel.test.mjs && backend\.venv\Scripts\python.exe -m pytest backend/tests/test_agent_api.py backend/tests/test_files.py -q`

### Task 3: Add durable customer, product-family, and SKU memory

**Files:**
- Create: `backend/app/domain/memory_schemas.py`, `backend/app/repositories/memories.py`, `backend/app/services/memory_service.py`, `backend/app/api/memories.py`
- Modify: `backend/app/domain/models.py`, `backend/app/main.py`, `backend/app/services/agent_orchestrator.py`
- Create: `src/pages/MemoryCenter.jsx`, `src/components/agent/MemoryContextCard.jsx`
- Modify: `src/App.jsx`, `src/services/apiClient.js`, `src/components/agent/AgentWorkbench.jsx`
- Test: `backend/tests/test_memories.py`, `backend/tests/test_agent_orchestrator.py`, `tests/agentConversationState.test.mjs`

**Interfaces:**
- Consumes: a user-scoped memory record, source task/message IDs, product-family key, SKU key, confidence, and expiry date.
- Produces: a reviewed memory context injected into planning, an editable Memory Center, and explicit source labels in Agent replies.

- [ ] **Step 1: Write failing tests that a `保温杯系列` memory is available to later tasks for the same user, but a changed capacity/size creates a SKU override instead of overwriting the family record.**

```python
context = memory_service.build_context(user_id="pilot", product_family_key="vacuum-cup")
assert context.family["material"] == "316 不锈钢"
assert context.sku["capacity_ml"] == 750
```

- [ ] **Step 2: Run the new memory tests and confirm no durable memory store or context injection exists.**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_memories.py -q`

- [ ] **Step 3: Add four scoped memory types: user/store preferences, product family defaults, SKU differences, and short-lived task context. Store source references, confidence, owner, and optional expiry on every record.**

- [ ] **Step 4: Require the orchestrator to show the user which memory fields it reused and ask for clarification on conflicting, expired, or low-confidence data. Exclude credentials, contacts, tokens, and transient price/inventory data.**

- [ ] **Step 5: Build a Memory Center where the user can inspect, edit, disable, delete, and set defaults for memories; add a compact Agent card showing reused fields and their source.**

- [ ] **Step 6: Run memory, orchestrator, and frontend state tests.**

Run: `node --test tests/agentConversationState.test.mjs && backend\.venv\Scripts\python.exe -m pytest backend/tests/test_memories.py backend/tests/test_agent_orchestrator.py -q`

### Task 4: Prove real Ark and Seedream execution under a budget guard

**Files:**
- Modify: `backend/app/config.py`, `backend/app/services/model_gateway.py`, `backend/app/services/image_service.py`
- Modify: `backend/app/api/usage.py`, `src/pages/UsageDashboard.jsx`
- Modify: `src/pages/Dashboard.jsx`, `src/pages/CreateTask.jsx`, `src/components/agent/ImageAssetBoard.jsx`
- Modify: `backend/.env.example`, `README.md`, `HANDOFF.md`
- Test: `backend/tests/test_model_gateway.py`, `backend/tests/test_images.py`, `backend/tests/test_usage.py`

**Interfaces:**
- Consumes: `ARK_API_KEY`, model aliases, per-request budget and timeout configuration.
- Produces: durable provider request IDs, usage records, controlled error messages, and a pilot budget-stop response.

- [ ] **Step 1: Write failing tests for an over-budget request and a provider timeout; assert that neither is silently retried as a paid call.**

```python
with pytest.raises(BudgetExceededError):
    gateway.run(request_with_estimated_cost_above_limit)
```

- [ ] **Step 2: Run the focused gateway tests and confirm the new budget branch is absent.**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_model_gateway.py backend/tests/test_images.py -q`

- [ ] **Step 3: Add configurable per-task budget, image count cap, timeout, and provider-error normalization.**

- [ ] **Step 4: Add an explicit `生成商品素材` entry on the dashboard, create-task page, and Agent starter prompts. Show the plan (`6 主图 + 8 详情图 + SKU 图`), estimated image count, and confirmation requirement before any paid generation.**

- [ ] **Step 5: Perform one user-authorized paid E2E acceptance for Luna, Terra, Sol, and one Seedream draft; record IDs and observed usage in the checklist.**

- [ ] **Step 6: Update documentation so Ark is the only recommended runtime path and OpenAI-only language is removed.**

### Task 5: Select and implement the first real 1688 integration boundary

**Files:**
- Create: `backend/app/integrations/1688_client.py`, `backend/app/integrations/1688_oauth.py`
- Create: `backend/app/repositories/connections.py`, `backend/app/api/connections.py`
- Modify: `backend/app/main.py`, `backend/app/services/confirmation_gate.py`, `src/pages/Connections.jsx`
- Test: `backend/tests/test_connections.py`, `backend/tests/test_security_and_recovery.py`

**Interfaces:**
- Consumes: official 1688 OAuth callback, encrypted server-side credentials, approved scope list.
- Produces: masked connection state and read-only product/supplier data; no external write method bypasses confirmation.

- [ ] **Step 1: Confirm the company has an official 1688 developer/OAuth path and identify the first allowed read scope.**

- [ ] **Step 2: Write a failing test proving a user can only see their own masked connection and cannot retrieve a raw credential.**

- [ ] **Step 3: Implement OAuth state/nonce validation, encrypted credential storage, refresh handling, and a read-only connection health endpoint.**

- [ ] **Step 4: Make Connections page read server state and remove `模拟完成授权`; retain an explicit unavailable state until credentials exist.**

- [ ] **Step 5: Add one approval-gated write adapter only after read-only data is accepted.**

### Task 6: Turn the four core skills into reviewable business outputs

**Files:**
- Modify: `backend/app/skills/product_data_prepare.py`, `backend/app/skills/supplier_compare.py`, `backend/app/skills/purchase_list_prepare.py`, `backend/app/skills/listing_draft_prepare.py`
- Modify: `backend/app/services/agent_orchestrator.py`, `src/components/agent/MessageTimeline.jsx`
- Test: `backend/tests/test_skills.py`, `backend/tests/test_agent_end_to_end.py`, `tests/agentMessageRendering.test.mjs`

**Interfaces:**
- Consumes: structured material manifest and optional 1688 read data.
- Produces: schema-validated drafts with source evidence, missing fields, confidence labels, and explicit next actions.

- [ ] **Step 1: Freeze one acceptance fixture for each core business flow: product data, supplier comparison, purchase list, and listing draft.**

- [ ] **Step 2: Write failing skill tests that require evidence/source references and prevent a completed result when required input fields are missing.**

- [ ] **Step 3: Implement output schemas and assistant copy that states `已完成`, `需要补充`, or `等待人工确认` in business language.**

- [ ] **Step 4: Render output summaries as cards/tables, not only conversational paragraphs; keep downloadable source files.**

- [ ] **Step 5: Run the four skill fixtures through the controlled Agent route.**

### Task 7: Production operations and multi-user readiness

**Files:**
- Modify: `backend/app/config.py`, `backend/app/database.py`, `backend/app/main.py`
- Create: `deploy/`, `docs/operations/runbook.md`, `docs/operations/backup-restore.md`
- Modify: `README.md`, `HANDOFF.md`, `verification/AGENT_PILOT_CHECKLIST.md`
- Test: `backend/tests/test_persistence.py`, `backend/tests/test_security_and_recovery.py`

**Interfaces:**
- Consumes: selected deployment target, database/storage provider, organization authentication provider.
- Produces: environment-specific configuration, backups, readiness endpoint, operational alerts, and role-based approval ownership.

- [ ] **Step 1: Decide whether the next release remains one internal local operator or becomes a cloud multi-user service.**

- [ ] **Step 2: For cloud service, replace single `pilot` identity with organization users/roles and move SQLite/files to managed database/object storage.**

- [ ] **Step 3: Add HTTPS/reverse-proxy deployment configuration, secret rotation instructions, backup retention, restore drill, and health monitoring.**

- [ ] **Step 4: Execute the full manual checklist on the selected deployment target and record paid-call evidence.**

# 1688 Agent Internal Pilot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a locally runnable, persistent 1688 Agent pilot to the existing React workbench so one internal user can chat with Luna/Terra/Sol, invoke business skills, generate Image 2 assets, approve gated actions, and inspect real usage records.

**Architecture:** Keep the current React/Vite interface and visual interactions, but make a Python 3.12 FastAPI process the only runtime entrypoint. FastAPI owns SQLite persistence, local file storage, OpenAI calls, skill orchestration, confirmation state transitions, audit logs, and usage aggregation; it also serves the compiled React `dist` directory. The browser talks only to same-origin `/api` endpoints and never receives either OpenAI key.

**Tech Stack:** React 18, Vite 8, Node's built-in test runner, Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, SQLite, official OpenAI Python SDK, Pytest, local filesystem storage.

**Spec:** [2026-09-02-agent-pilot-design.md](../specs/2026-09-02-agent-pilot-design.md)

## Global Constraints

- Preserve the existing typography, spacing, navigation, hover states, modal focus behavior, responsive sidebar behavior, and page transitions. New Agent UI must reuse the current design tokens and shared UI components.
- The pilot is single-tenant and internal, but it must still require an internal session before model, file, image, confirmation, audit, or usage APIs can be used.
- Store `OPENAI_API_KEY` and `OPENAI_ADMIN_KEY` only in the backend environment. Never serialize them, log them, commit them, or expose them through Vite variables.
- Manual model selection is the default. `auto-preview` may recommend a model, but cannot silently change the selected model in this pilot.
- Natural-language replies such as “可以” or “继续” never count as final approval. Only a versioned confirmation API call from the explicit UI button may release a gated action.
- All retries are bounded. Model and image calls get at most two retries for retryable transport/rate-limit failures; external actions are never automatically retried after an ambiguous result.
- Local uploads are verified server-side by size, extension, MIME type, and file signature where supported. Client-side validation is only an early convenience.
- The current directory is not a Git repository. Therefore this plan uses verification checkpoints instead of commit commands. Do not initialize Git or manufacture commit history without the user's explicit request.
- Use UTC timestamps in storage and ISO 8601 in APIs; convert to local display time only in React.
- Every API failure uses the envelope `{ "error": { "code": string, "message": string, "retryable": boolean, "details": object } }`.

## Target File Map

```text
1688-agent-workbench/
├── backend/
│   ├── pyproject.toml
│   ├── .env.example
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── errors.py
│   │   ├── domain/{enums.py,models.py,schemas.py}
│   │   ├── api/{health.py,session.py,conversations.py,tasks.py,confirmations.py,files.py,images.py,usage.py,audit.py}
│   │   ├── repositories/{conversations.py,tasks.py,confirmations.py,usage.py}
│   │   ├── services/{model_gateway.py,usage_recorder.py,skill_registry.py,confirmation_gate.py,file_store.py,image_service.py,usage_reconciler.py,recovery.py,session_service.py}
│   │   └── skills/{intent_extract.py,product_data_prepare.py,listing_draft_prepare.py,supplier_compare.py,purchase_list_prepare.py,store_diagnosis.py,product_asset_plan.py,product_image_generate.py}
│   └── tests/{conftest.py,test_health.py,test_persistence.py,test_model_gateway.py,test_conversations.py,test_skills.py,test_confirmations.py,test_files.py,test_images.py,test_usage.py,test_security_and_recovery.py}
├── src/
│   ├── components/agent/{AgentWorkbench.jsx,ModelControls.jsx,MessageTimeline.jsx,ConfirmationCard.jsx,ModelCompareModal.jsx,ImageAssetBoard.jsx}
│   ├── hooks/useAgentConversation.js
│   ├── pages/{UsageDashboard.jsx,Login.jsx}
│   ├── services/{apiClient.js,uploadAdapter.js}
│   └── data/{agentModel.js,usageModel.js}
├── tests/{apiClient.test.mjs,agentModel.test.mjs,usageModel.test.mjs}
├── start-agent-pilot.bat
└── verification/AGENT_PILOT_CHECKLIST.md
```

---

### Task 1: Create the FastAPI Runtime, Configuration, Database, and Static Hosting

**Files:**

- Create: `backend/pyproject.toml`
- Create: `backend/.env.example`
- Create: `backend/app/__init__.py`
- Create: `backend/app/config.py`
- Create: `backend/app/database.py`
- Create: `backend/app/errors.py`
- Create: `backend/app/api/__init__.py`
- Create: `backend/app/api/health.py`
- Create: `backend/app/main.py`
- Create: `backend/tests/conftest.py`
- Create: `backend/tests/test_health.py`
- Create: `start-agent-pilot.bat`
- Modify: `.gitignore`

- [ ] **Step 1: Write failing health and static-fallback tests**

```python
# backend/tests/test_health.py
def test_health_reports_database(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}

def test_unknown_api_route_is_json_not_spa(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
```

- [ ] **Step 2: Run the focused test and confirm the import/test failure**

Run: `py -3.12 -m pytest backend/tests/test_health.py -v`

Expected: FAIL because `backend.app.main` does not exist.

- [ ] **Step 3: Add the backend package and dependencies**

Use this dependency set in `backend/pyproject.toml`:

```toml
[project]
name = "agent-1688-pilot"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "fastapi>=0.116",
  "uvicorn[standard]>=0.35",
  "sqlalchemy>=2.0",
  "pydantic-settings>=2.10",
  "openai>=2.0",
  "python-multipart>=0.0.20",
  "httpx>=0.28"
]

[project.optional-dependencies]
test = ["pytest>=8.4", "pytest-asyncio>=1.0"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [ ] **Step 4: Implement typed settings and a testable database factory**

`Settings` must expose these exact fields:

```python
database_url: str = "sqlite:///./data/agent-pilot.db"
storage_dir: Path = Path("./data/storage")
frontend_dist_dir: Path = Path("../dist")
openai_api_key: SecretStr | None = None
openai_admin_key: SecretStr | None = None
openai_project_id: str | None = None
model_luna: str = "gpt-5.6-luna"
model_terra: str = "gpt-5.6-terra"
model_sol: str = "gpt-5.6-sol"
image_model: str = "gpt-image-2"
internal_access_token: SecretStr
safety_hash_secret: SecretStr
max_upload_bytes: int = 52_428_800
```

`create_engine_and_session(settings)` must create parent directories, set SQLite `check_same_thread=False`, and return an engine plus `sessionmaker(expire_on_commit=False)`.

- [ ] **Step 5: Implement the application factory and health route**

Expose `create_app(settings: Settings | None = None) -> FastAPI`. Register all `/api` routes before the SPA fallback. If `frontend_dist_dir/index.html` exists, serve assets under their real paths and return `index.html` for non-API routes; if it does not exist, return a clear `503 frontend_not_built` response at `/`.

- [ ] **Step 6: Add local environment and start scripts**

`backend/.env.example` contains blank key values, loopback-safe defaults, and comments explaining the runtime/Admin key separation. `start-agent-pilot.bat` must:

1. stop if `backend\.venv\Scripts\python.exe` is missing and print the one-time install command;
2. run `npm run build` and stop on failure;
3. launch `uvicorn app.main:app --host 127.0.0.1 --port 8131` from `backend`.

Ignore `backend/.env`, `backend/data/`, `backend/.venv/`, and `dist/` in `.gitignore` even though Git is not currently initialized.

- [ ] **Step 7: Verify Task 1**

Run:

```powershell
py -3.12 -m pip install -e ".\backend[test]"
py -3.12 -m pytest backend/tests/test_health.py -v
npm run build
```

Expected: health tests pass and Vite produces `dist/index.html`.

### Task 2: Add Persistent Domain Models and Repositories

**Files:**

- Create: `backend/app/domain/__init__.py`
- Create: `backend/app/domain/enums.py`
- Create: `backend/app/domain/models.py`
- Create: `backend/app/domain/schemas.py`
- Create: `backend/app/repositories/__init__.py`
- Create: `backend/app/repositories/conversations.py`
- Create: `backend/app/repositories/tasks.py`
- Create: `backend/app/repositories/confirmations.py`
- Create: `backend/app/repositories/usage.py`
- Create: `backend/tests/test_persistence.py`
- Modify: `backend/app/main.py`

- [ ] **Step 1: Write a failing persistence/restart test**

```python
def test_task_and_audit_survive_new_session(session_factory):
    with session_factory() as first:
        task = Task(title="整理保温杯资料", status=TaskStatus.RUNNING)
        first.add(task)
        first.flush()
        first.add(AuditLog(actor_id="pilot", action="task.created", target_id=task.id))
        first.commit()

    with session_factory() as second:
        saved = second.get(Task, task.id)
        assert saved.title == "整理保温杯资料"
        assert second.scalar(select(func.count(AuditLog.id))) == 1
```

- [ ] **Step 2: Run the focused test and confirm it fails**

Run: `py -3.12 -m pytest backend/tests/test_persistence.py -v`

Expected: FAIL because domain models do not exist.

- [ ] **Step 3: Implement enums and all pilot tables**

Use string enums for API/DB stability. Required enums are `TaskStatus`, `RunStatus`, `ModelMode`, `RiskLevel`, `ConfirmationStatus`, `MessageRole`, and `FileStatus`. Create the 13 spec tables with these minimum columns:

| Table | Required columns |
|---|---|
| `users` | `id`, `display_name`, `created_at` |
| `conversations` | `id`, `user_id`, `title`, `active_model_mode`, `created_at`, `updated_at` |
| `messages` | `id`, `conversation_id`, `role`, `content_json`, `model_call_id`, `created_at` |
| `tasks` | `id`, `user_id`, `conversation_id`, `skill_name`, `title`, `status`, `input_json`, `output_json`, `error_json`, `created_at`, `updated_at` |
| `task_runs` | `id`, `task_id`, `attempt`, `status`, `started_at`, `finished_at`, `error_json` |
| `skill_runs` | `id`, `task_run_id`, `skill_name`, `skill_version`, `risk_level`, `input_json`, `output_json`, `status` |
| `model_calls` | `id`, `task_run_id`, `skill_run_id`, `response_id`, `model`, `reasoning_effort`, token fields, `latency_ms`, `status`, `error_code`, `created_at` |
| `image_calls` | `id`, `task_run_id`, `response_id`, `model`, `prompt`, `size`, `quality`, `reference_file_ids_json`, `usage_json`, `attempt`, `accepted`, `created_at` |
| `files` | `id`, `user_id`, `original_name`, `stored_name`, `mime_type`, `size_bytes`, `sha256`, `status`, `created_at` |
| `confirmation_requests` | `id`, `task_id`, `action_type`, `risk_level`, `summary`, `payload_json`, `status`, `version`, `expires_at`, `resolved_by`, `resolved_at` |
| `audit_logs` | `id`, `actor_id`, `action`, `target_type`, `target_id`, `details_json`, `created_at` |
| `price_snapshots` | `id`, `model`, `input_price`, `cached_input_price`, `output_price`, `image_price_json`, `effective_from`, `source_url` |
| `usage_reconciliations` | `id`, `period_start`, `period_end`, `local_json`, `official_json`, `difference_json`, `status`, `created_at` |

Add indexes on foreign keys, statuses, `created_at`, `model`, and confirmation `(status, expires_at)`. Use UUID strings generated server-side. Store JSON in SQLAlchemy `JSON`, not serialized text.

- [ ] **Step 4: Implement repository boundaries**

Repositories receive a SQLAlchemy `Session` and never commit implicitly. Required methods:

```python
ConversationRepository.create(user_id, title, model_mode)
ConversationRepository.append_message(conversation_id, role, content, model_call_id=None)
ConversationRepository.list_messages(conversation_id)
TaskRepository.create(...)
TaskRepository.start_run(task_id)
TaskRepository.finish_run(run_id, status, output=None, error=None)
ConfirmationRepository.get_for_update(confirmation_id)
UsageRepository.record_model_call(...)
UsageRepository.record_image_call(...)
```

- [ ] **Step 5: Create tables on pilot startup and seed one internal user**

Call `Base.metadata.create_all(engine)` in the application lifespan. Seed user id `pilot` only if it is absent. Do not overwrite an existing display name.

- [ ] **Step 6: Verify Task 2**

Run: `py -3.12 -m pytest backend/tests/test_persistence.py -v`

Expected: all persistence tests pass against a temporary SQLite database.

### Task 3: Implement the OpenAI Responses Gateway and Raw Usage Recording

**Files:**

- Create: `backend/app/services/model_gateway.py`
- Create: `backend/app/services/usage_recorder.py`
- Create: `backend/tests/test_model_gateway.py`
- Modify: `backend/app/domain/schemas.py`
- Modify: `backend/app/repositories/usage.py`

- [ ] **Step 1: Write failing gateway tests with an injected fake client**

Cover exact model mapping, response persistence, reasoning effort forwarding, cached-token extraction, and bounded retry:

```python
@pytest.mark.parametrize(("mode", "model"), [
    ("manual-luna", "gpt-5.6-luna"),
    ("manual-terra", "gpt-5.6-terra"),
    ("manual-sol", "gpt-5.6-sol"),
])
def test_manual_mode_maps_to_exact_model(gateway, fake_openai, mode, model):
    result = gateway.run(ModelRunRequest(
        conversation_id="c1", model_mode=mode, reasoning_effort="low",
        input_items=[{"role": "user", "content": "提取采购需求"}],
        safety_identifier="safe-user-1"
    ))
    assert fake_openai.last_request["model"] == model
    assert result.usage.total_tokens == 150
```

- [ ] **Step 2: Run and confirm the focused test fails**

Run: `py -3.12 -m pytest backend/tests/test_model_gateway.py -v`

- [ ] **Step 3: Add exact request/result contracts**

```python
class UsageBreakdown(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0

class ModelRunRequest(BaseModel):
    conversation_id: str
    task_run_id: str | None = None
    skill_run_id: str | None = None
    model_mode: ModelMode
    reasoning_effort: str = "low"
    input_items: list[dict]
    safety_identifier: str

class ModelRunResult(BaseModel):
    response_id: str
    model: str
    output_text: str
    usage: UsageBreakdown
    latency_ms: int
    raw_status: str
```

- [ ] **Step 4: Implement `ModelGateway.run`**

Call `client.responses.create(model=..., input=..., reasoning={"effort": ...}, safety_identifier=...)`. Treat `auto-preview` as a recommendation result only: return a structured recommendation without launching a second model. Record one `model_calls` row for every success or failure. Retry only 408/429/5xx and transport failures with delays of 0.5 and 1.5 seconds; do not retry validation, authentication, or safety refusals.

Keep one explicit model catalog in `model_gateway.py`: Luna accepts `low|medium|high|xhigh|max`; Terra and Sol accept `low|medium|high|xhigh|max|ultra`. Before the first paid pilot run, expose a backend capability check that lists the configured model ids through the runtime key and reports unavailable ids without leaking credentials. If the account does not expose a configured id or reasoning level, return `model_unavailable`/`reasoning_effort_unsupported`; never silently substitute another model.

- [ ] **Step 5: Verify Task 3**

Run: `py -3.12 -m pytest backend/tests/test_model_gateway.py -v`

Expected: fake-client tests pass without a real API key.

### Task 4: Add Conversation, Model Comparison, and Task APIs

**Files:**

- Create: `backend/app/api/conversations.py`
- Create: `backend/app/api/tasks.py`
- Create: `backend/tests/test_conversations.py`
- Modify: `backend/app/main.py`
- Modify: `backend/app/domain/schemas.py`
- Modify: `backend/app/repositories/conversations.py`
- Modify: `backend/app/repositories/tasks.py`

- [ ] **Step 1: Write failing API tests**

Required cases:

- create/list/read conversations;
- send a message and persist user + assistant messages;
- request comparison with two or three distinct models;
- guarantee comparison calls receive the same immutable context snapshot;
- reject unsupported model ids and reasoning efforts;
- list a task with its runs and structured error.

```python
def test_compare_uses_same_context_snapshot(client, fake_gateway):
    response = client.post("/api/conversations/c1/compare", json={
        "model_modes": ["manual-luna", "manual-terra"],
        "reasoning_effort": "low",
        "message": "比较三家供应商"
    })
    assert response.status_code == 200
    assert fake_gateway.requests[0].input_items == fake_gateway.requests[1].input_items
```

- [ ] **Step 2: Run and confirm the focused tests fail**

Run: `py -3.12 -m pytest backend/tests/test_conversations.py -v`

- [ ] **Step 3: Implement API contracts**

Endpoints and response guarantees:

```text
POST   /api/conversations
GET    /api/conversations
GET    /api/conversations/{id}
POST   /api/conversations/{id}/messages
POST   /api/conversations/{id}/compare
GET    /api/models
GET    /api/tasks
GET    /api/tasks/{id}
POST   /api/tasks/{id}/retry
```

Message requests include `content`, `model_mode`, `reasoning_effort`, and optional `skill_name`. Comparison accepts 2–3 unique manual modes. Return `422 unsupported_model_mode` for anything else. Retry creates a new `task_run`; it never mutates the prior run.

- [ ] **Step 4: Implement transaction boundaries**

Persist the user message before the OpenAI call. On success, persist assistant output and mark the run complete in one transaction. On failure, retain the user message, persist a failed model call/run, and return a retryable error envelope.

- [ ] **Step 5: Verify Task 4**

Run: `py -3.12 -m pytest backend/tests/test_conversations.py -v`

### Task 5: Build the Homepage Chat Workbench and Manual Model Controls

**Files:**

- Create: `src/services/apiClient.js`
- Create: `src/data/agentModel.js`
- Create: `src/hooks/useAgentConversation.js`
- Create: `src/components/agent/AgentWorkbench.jsx`
- Create: `src/components/agent/ModelControls.jsx`
- Create: `src/components/agent/MessageTimeline.jsx`
- Create: `src/components/agent/ModelCompareModal.jsx`
- Create: `tests/apiClient.test.mjs`
- Create: `tests/agentModel.test.mjs`
- Modify: `src/pages/Dashboard.jsx`
- Modify: `src/styles.css`

- [ ] **Step 1: Write failing pure-logic and API-client tests**

```javascript
test('api client preserves structured retryable errors', async () => {
  const client = createApiClient(async () => new Response(JSON.stringify({
    error: { code: 'rate_limited', message: '稍后重试', retryable: true, details: {} }
  }), { status: 429, headers: { 'content-type': 'application/json' } }));
  await assert.rejects(() => client.sendMessage('c1', payload),
    error => error.code === 'rate_limited' && error.retryable === true);
});

test('auto preview never replaces the selected manual model', () => {
  assert.equal(applyRecommendation('manual-luna', 'manual-sol'), 'manual-luna');
});
```

- [ ] **Step 2: Run and confirm the frontend tests fail**

Run: `node --test tests/apiClient.test.mjs tests/agentModel.test.mjs`

- [ ] **Step 3: Implement a same-origin API client**

`createApiClient(fetchImpl = fetch)` exposes `createConversation`, `listConversations`, `getConversation`, `sendMessage`, `compareModels`, `listTasks`, and `retryTask`. Always send `credentials: 'same-origin'`; parse the standard error envelope into `ApiError(code, message, retryable, details, status)`.

- [ ] **Step 4: Implement chat state without duplicating server truth**

`useAgentConversation` owns transient composer/loading/compare state but treats API responses as canonical. On initial dashboard entry, create or restore the latest conversation. Disable duplicate sends while a request is pending; preserve the draft after a failed send.

- [ ] **Step 5: Add the workbench to the current dashboard**

Keep the existing scenario switch and dashboard cards. Add a full-width Agent workbench directly below the hero/summary area with:

- scrollable message timeline;
- multiline composer and file affordance;
- model selector for Luna/Terra/Sol plus Auto Preview;
- reasoning selector using only efforts supported by the chosen model;
- “对比模型” modal with 2–3 manual choices;
- structured task/skill status rows;
- retry button only for retryable failures.

Do not remove existing quick links, statistics, or recent tasks. Use the existing fade/hover/modal patterns.

Populate the displayed user name from `GET /api/session` and all dates from API timestamps/current locale time. Remove any runtime dependency on the prototype's fixed “Ziho” and “8月12日 / AUG 2026” values.

- [ ] **Step 6: Verify Task 5**

Run:

```powershell
node --test tests/apiClient.test.mjs tests/agentModel.test.mjs
npm run test
npm run build
```

Expected: all existing interactions remain covered and production build succeeds.

### Task 6: Implement the Skill Registry and the First Business Skills

**Files:**

- Create: `backend/app/services/skill_registry.py`
- Create: `backend/app/skills/__init__.py`
- Create: `backend/app/skills/intent_extract.py`
- Create: `backend/app/skills/product_data_prepare.py`
- Create: `backend/app/skills/listing_draft_prepare.py`
- Create: `backend/app/skills/supplier_compare.py`
- Create: `backend/app/skills/purchase_list_prepare.py`
- Create: `backend/app/skills/store_diagnosis.py`
- Create: `backend/app/skills/product_asset_plan.py`
- Create: `backend/tests/test_skills.py`
- Modify: `backend/app/api/tasks.py`
- Modify: `backend/app/api/conversations.py`

- [ ] **Step 1: Write failing registry and schema tests**

Test that unknown skills return `404 unknown_skill`, input validation occurs before any model call, every run records skill/version/risk, and outputs conform to the declared Pydantic schema.

```python
def test_unknown_skill_never_calls_model(skill_executor, fake_gateway):
    with pytest.raises(UnknownSkillError):
        skill_executor.execute("send_money", context, {})
    assert fake_gateway.requests == []
```

- [ ] **Step 2: Run and confirm failure**

Run: `py -3.12 -m pytest backend/tests/test_skills.py -v`

- [ ] **Step 3: Implement registry contracts**

```python
class SkillDefinition(BaseModel):
    name: str
    version: str
    risk_level: RiskLevel
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    default_model_mode: ModelMode

class SkillRunResult(BaseModel):
    skill_run_id: str
    task_id: str
    status: RunStatus
    output: dict | None
    confirmation_request_id: str | None = None
```

`SkillExecutor.execute(skill_name, context, payload)` validates input, opens task/run/skill rows, invokes the handler, validates output, then commits final state. It records invalid model output as `invalid_skill_output` and retains the raw response id for diagnosis.

- [ ] **Step 4: Implement exact first-batch text skill outputs**

| Skill | Required structured output |
|---|---|
| `intent_extract` | `scenario`, `goal`, `entities`, `missing_fields`, `suggested_skill` |
| `product_data_prepare` | normalized `product`, `attributes`, `evidence`, `missing_fields` |
| `listing_draft_prepare` | `title`, `selling_points`, `description_sections`, `compliance_warnings` |
| `supplier_compare` | `dimensions`, `suppliers`, `scores`, `risks`, `recommendation` |
| `purchase_list_prepare` | `items`, `quantity`, `target_price`, `supplier_constraints`, `missing_fields` |
| `store_diagnosis` | `findings`, `severity`, `evidence`, `recommended_actions` |
| `product_asset_plan` | exactly 6 main-image slots, 8 detail-image slots, SKU slots, and per-slot `source_strategy` (`generate`, `edit`, `layout`, `reuse`) |

Use Terra as the default for business drafting/comparison, Luna for intent extraction, and Sol only when the user manually chooses it or explicitly requests deeper review. This is a visible default, not hidden routing.

- [ ] **Step 5: Connect explicit skills to conversation messages**

When `skill_name` is present, the conversation endpoint calls the registry instead of generic chat and appends a structured assistant message with `task_id`, `skill_run_id`, output, and next required input.

- [ ] **Step 6: Verify Task 6**

Run: `py -3.12 -m pytest backend/tests/test_skills.py -v`

### Task 7: Implement the Human Confirmation Gate and Integrate the Existing Confirmation UI

**Files:**

- Create: `backend/app/services/confirmation_gate.py`
- Create: `backend/app/api/confirmations.py`
- Create: `backend/tests/test_confirmations.py`
- Create: `src/components/agent/ConfirmationCard.jsx`
- Modify: `src/services/apiClient.js`
- Modify: `src/hooks/useAgentConversation.js`
- Modify: `src/pages/Confirmations.jsx`
- Modify: `src/state/AppState.jsx`
- Modify: `src/styles.css`
- Modify: `backend/app/main.py`

- [ ] **Step 1: Write failing state-machine tests**

Cover pending → approved/rejected/expired, optimistic versioning, idempotency, audit creation, and the hard rule that chat text cannot approve:

```python
def test_plain_text_confirmation_does_not_release_action(client, pending_confirmation):
    client.post("/api/conversations/c1/messages", json={
        "content": "可以，继续", "model_mode": "manual-luna", "reasoning_effort": "low"
    })
    saved = client.get(f"/api/confirmations/{pending_confirmation.id}").json()
    assert saved["status"] == "pending"

def test_approve_is_idempotent(client, pending_confirmation):
    payload = {"version": 1, "idempotency_key": "approve-001"}
    first = client.post(f"/api/confirmations/{pending_confirmation.id}/approve", json=payload)
    second = client.post(f"/api/confirmations/{pending_confirmation.id}/approve", json=payload)
    assert first.json() == second.json()
```

- [ ] **Step 2: Run and confirm failure**

Run: `py -3.12 -m pytest backend/tests/test_confirmations.py -v`

- [ ] **Step 3: Implement risk policy and gate service**

The gate must pause these action classes: publish/unpublish/store changes, supplier communication, purchase-order submission, payment/recharge/budget change, delete/overwrite, and third-party account writes. `request()` stores a summary and exact payload snapshot. `approve(id, version, actor_id, idempotency_key)` and `reject(...)` lock/read the current row, verify version/status/expiry, write an audit row, and return the stable resolution result.

- [ ] **Step 4: Implement confirmation APIs**

```text
GET  /api/confirmations?status=pending
GET  /api/confirmations/{id}
POST /api/confirmations/{id}/approve
POST /api/confirmations/{id}/reject
```

Return `409 confirmation_version_conflict` for stale versions, `410 confirmation_expired` after expiry, and the prior result for a repeated idempotency key.

- [ ] **Step 5: Replace LocalStorage-only resolution with API-backed resolution**

Keep the current confirmation page and modal visuals. Load confirmation records from the backend, show payload diff/summary, keep only one final approval action, and use the existing modal focus trap/Escape behavior. Render the same approval card inline in Agent chat. The explicit button generates one UUID idempotency key per user click and keeps it for retries.

If the gate reports missing information, the inline card lists the required fields and the next chat reply may fill them. The backend validates that reply, writes a new payload snapshot, increments the confirmation version, and returns the revised card. The user must still click the explicit approval button for that exact version.

- [ ] **Step 6: Verify Task 7**

Run:

```powershell
py -3.12 -m pytest backend/tests/test_confirmations.py -v
npm run test
npm run build
```

### Task 8: Replace Simulated Uploads with Real Server Uploads

**Files:**

- Create: `backend/app/services/file_store.py`
- Create: `backend/app/api/files.py`
- Create: `backend/tests/test_files.py`
- Create: `src/services/uploadAdapter.js`
- Modify: `src/pages/CreateTask.jsx`
- Modify: `src/services/localUploadAdapter.js`
- Modify: `src/services/apiClient.js`
- Modify: `src/state/AppState.jsx`
- Modify: `backend/app/main.py`

- [ ] **Step 1: Write failing upload tests**

Test valid image/CSV/XLSX/PDF/DOCX uploads, extension mismatch, MIME mismatch, bad signature, over-limit files, SHA-256 deduplication behavior, and missing-file download.

```python
def test_png_extension_with_text_body_is_rejected(client):
    response = client.post("/api/files", files={"file": ("fake.png", b"plain text", "image/png")})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "file_signature_mismatch"
```

- [ ] **Step 2: Run and confirm failure**

Run: `py -3.12 -m pytest backend/tests/test_files.py -v`

- [ ] **Step 3: Implement atomic local storage**

Stream into `storage_dir/tmp/{uuid}.part`, update SHA-256 and size while reading, validate, then atomically move to `storage_dir/files/{sha256[:2]}/{uuid}{suffix}`. On any error, close and delete only that `.part` file. Never use the original filename as a path component.

Supported extensions are `.png`, `.jpg`, `.jpeg`, `.webp`, `.csv`, `.xlsx`, `.pdf`, and `.docx`. The size ceiling is `max_upload_bytes`. Persist `files.status=ready` only after the atomic move succeeds.

- [ ] **Step 4: Add file APIs**

```text
POST   /api/files
GET    /api/files
GET    /api/files/{id}
GET    /api/files/{id}/content
DELETE /api/files/{id}
```

Deletion is a gated operation when a file is referenced by a task; otherwise soft-delete the DB row and retain an audit record.

- [ ] **Step 5: Implement browser upload progress/cancel/retry**

Use `XMLHttpRequest` in `uploadAdapter.js` because upload progress is required. Expose `uploadFile(file, { onProgress, signal })`. Show real byte progress, server validation errors, cancel, and retry in `CreateTask`. Keep `localUploadAdapter.js` only as a deprecated compatibility wrapper that calls the new adapter; remove FileReader-as-upload behavior.

- [ ] **Step 6: Verify Task 8**

Run:

```powershell
py -3.12 -m pytest backend/tests/test_files.py -v
npm run test
npm run build
```

### Task 9: Add GPT-Image-2 Generation, Editing, Versioning, and Asset Review

**Files:**

- Create: `backend/app/services/image_service.py`
- Create: `backend/app/skills/product_image_generate.py`
- Create: `backend/app/api/images.py`
- Create: `backend/tests/test_images.py`
- Create: `src/components/agent/ImageAssetBoard.jsx`
- Modify: `src/services/apiClient.js`
- Modify: `src/components/agent/AgentWorkbench.jsx`
- Modify: `src/styles.css`
- Modify: `backend/app/main.py`

- [ ] **Step 1: Write failing image-service tests with a fake OpenAI Images client**

Cover generation, edit with reference files, usage persistence, retry limits, rejected versions, accepted version uniqueness, and a failed response that contains no image bytes.

```python
def test_accepting_new_version_unaccepts_old_version(image_service, two_versions):
    image_service.accept(two_versions.second.id, actor_id="pilot")
    assert image_service.get(two_versions.first.id).accepted is False
    assert image_service.get(two_versions.second.id).accepted is True
```

- [ ] **Step 2: Run and confirm failure**

Run: `py -3.12 -m pytest backend/tests/test_images.py -v`

- [ ] **Step 3: Implement image request/result contracts**

```python
class ImageGenerateRequest(BaseModel):
    task_id: str
    prompt: str
    size: Literal["1024x1024", "1536x1024", "1024x1536"]
    quality: Literal["low", "medium", "high"]
    reference_file_ids: list[str] = []
    slot_key: str

class ImageRunResult(BaseModel):
    image_call_id: str
    file_id: str
    slot_key: str
    version: int
    accepted: bool
    usage: dict
```

- [ ] **Step 4: Implement GPT-Image-2 calls**

Use the Images API for a one-shot generation and image edit with uploaded references. Keep prompt, size, quality, reference file ids, attempt, OpenAI response id, usage payload, output file id, and latency. Decode output only in backend memory, save it through `FileStore`, and never place base64 image data in JSON responses or logs.

For multi-turn refinements, persist the previous response/image lineage and use the Responses image workflow only when the user explicitly chooses “继续修改此版本”.

- [ ] **Step 5: Register the image skill and add asset review UI**

`product_image_generate` requires a `product_asset_plan` slot. The Agent asset board groups images by `slot_key`, shows version history, reference source, prompt/quality metadata, and explicit “采用此版本” / “放弃” actions. “采用” changes review state only; it does not publish externally.

- [ ] **Step 6: Verify Task 9**

Run:

```powershell
py -3.12 -m pytest backend/tests/test_images.py -v
npm run test
npm run build
```

### Task 10: Add Local Usage Analytics and Official Usage Reconciliation

**Files:**

- Create: `backend/app/services/usage_reconciler.py`
- Create: `backend/app/api/usage.py`
- Create: `backend/tests/test_usage.py`
- Create: `src/data/usageModel.js`
- Create: `src/pages/UsageDashboard.jsx`
- Create: `tests/usageModel.test.mjs`
- Modify: `src/App.jsx`
- Modify: `src/components/Shell.jsx`
- Modify: `src/services/apiClient.js`
- Modify: `src/styles.css`
- Modify: `backend/app/main.py`

- [ ] **Step 1: Write failing aggregation and reconciliation tests**

Test model/task/skill/day grouping; separate image calls from text calls; keep tokens and estimated money distinct; compute local-vs-official differences; gracefully report missing Admin key.

```python
def test_summary_separates_text_and_image_costs(usage_service, seeded_calls):
    summary = usage_service.summary(start="2026-09-01", end="2026-09-02")
    assert summary.text.total_tokens > 0
    assert summary.images.generated_count == 2
    assert summary.estimated_cost.total == summary.text.estimated_cost + summary.images.estimated_cost
```

- [ ] **Step 2: Run and confirm failure**

Run: `py -3.12 -m pytest backend/tests/test_usage.py -v`

- [ ] **Step 3: Implement usage APIs**

```text
GET  /api/usage/summary?start=&end=&group_by=model|skill|task|day
GET  /api/usage/tasks/{task_id}
POST /api/usage/reconcile
GET  /api/usage/reconciliations
```

The summary returns raw token/image counts, latency/failure metrics, and estimates based on the price snapshot whose `effective_from` applies to the call time. Never claim estimates are invoice totals.

- [ ] **Step 4: Implement official reconciliation**

`UsageReconciler` uses only `OPENAI_ADMIN_KEY` and optional project id to fetch official Usage/Costs data for the requested period. Persist the official payload subset, local aggregation, absolute and percentage differences, and `matched|warning|unavailable`. Do not run it automatically more than once per day in the pilot.

- [ ] **Step 5: Build the usage dashboard**

Add route `#/usage` and a navigation item “用量分析”. Show:

- total calls, text tokens, images, failure rate, median latency;
- Luna/Terra/Sol/Image 2 split;
- per-skill and per-task drilldown;
- estimated cost versus official reconciled cost;
- date filter and reconciliation status.

Use the current card/table visual language and responsive behavior.

- [ ] **Step 6: Verify Task 10**

Run:

```powershell
py -3.12 -m pytest backend/tests/test_usage.py -v
node --test tests/usageModel.test.mjs
npm run test
npm run build
```

### Task 11: Add Internal Session Protection, Safety Identifiers, Recovery, and Audit APIs

**Files:**

- Create: `backend/app/services/session_service.py`
- Create: `backend/app/services/recovery.py`
- Create: `backend/app/api/session.py`
- Create: `backend/app/api/audit.py`
- Create: `backend/tests/test_security_and_recovery.py`
- Create: `src/pages/Login.jsx`
- Modify: `backend/tests/conftest.py`
- Modify: `backend/app/main.py`
- Modify: `backend/app/services/model_gateway.py`
- Modify: `src/App.jsx`
- Modify: `src/services/apiClient.js`
- Modify: `src/pages/AuditLog.jsx`

- [ ] **Step 1: Write failing security/recovery tests**

Required cases:

- protected endpoints return `401 session_required` without a session;
- login accepts only the configured internal access token;
- cookie is `HttpOnly`, `SameSite=Strict`, and scoped to `/`;
- safety identifier is stable for one user but cannot reveal the user id;
- startup marks stale `running` task runs as `interrupted` and leaves confirmations pending/expired according to time;
- API/log output never contains either configured key.

- [ ] **Step 2: Run and confirm failure**

Run: `py -3.12 -m pytest backend/tests/test_security_and_recovery.py -v`

- [ ] **Step 3: Implement the internal session flow**

```text
POST /api/session       { "access_token": "..." }
GET  /api/session
DELETE /api/session
```

After token verification with `secrets.compare_digest`, create a signed, expiring session cookie containing only user id and expiry. Protect every endpoint except health, session creation, and static assets. `Login.jsx` must render inside the existing design system and restore the intended hash route after login.

Update `backend/tests/conftest.py` so the default `client` fixture logs in with the test token, and add an `anonymous_client` fixture for explicit 401 tests. This keeps all earlier API tests valid once protection is enabled.

- [ ] **Step 4: Implement privacy-safe OpenAI identifiers**

Compute `safety_identifier = HMAC-SHA256(safety_hash_secret, user_id).hexdigest()` on the backend. Never send email, display name, raw IP, or local path as the safety identifier.

- [ ] **Step 5: Implement startup recovery and audit reading**

At startup:

1. mark task runs left `running` as `interrupted`;
2. mark their tasks `needs_attention`;
3. expire confirmations past `expires_at`;
4. remove only orphan `.part` files older than 24 hours under the verified temp directory.

Expose `GET /api/audit` with action/date/target filters and pagination. Replace the current LocalStorage audit list with this API, retaining the same UI.

- [ ] **Step 6: Verify Task 11**

Run:

```powershell
py -3.12 -m pytest backend/tests/test_security_and_recovery.py -v
npm run test
npm run build
```

### Task 12: Complete Cross-Layer Verification and Trial Handoff

**Files:**

- Create: `backend/tests/test_pilot_workflow.py`
- Create: `verification/AGENT_PILOT_CHECKLIST.md`
- Modify: `README.md`
- Modify: `package.json`
- Modify: `start-agent-pilot.bat`
- Modify: `build-production.bat`

- [ ] **Step 1: Add one full API workflow integration test**

Add `backend/tests/test_pilot_workflow.py` covering:

1. login;
2. create conversation;
3. upload a product file;
4. invoke `product_data_prepare` through a fake gateway;
5. create and explicitly approve a gated action;
6. generate and accept an image through a fake Images client;
7. read task, audit, and usage summaries;
8. construct a second app/session against the same SQLite file and confirm data persists.

- [ ] **Step 2: Add unified verification scripts**

Update `package.json`:

```json
{
  "scripts": {
    "test:frontend": "node --test tests/*.test.mjs",
    "test:backend": "py -3.12 -m pytest backend/tests -q",
    "check": "npm run test:frontend && npm run build && npm run test:backend"
  }
}
```

Preserve any existing scripts that are still used. Make `build-production.bat` run `npm ci`, `npm run check`, and print the exact `start-agent-pilot.bat` launch instruction.

- [ ] **Step 3: Write the operator/trial checklist**

`verification/AGENT_PILOT_CHECKLIST.md` must contain executable checks for:

- Luna/Terra/Sol manual runs and one 2-model comparison;
- at least four text skills and the image skill;
- real progress, cancel, format error, and over-limit upload;
- explicit approval, rejection, stale-version conflict, and proof that chat text cannot approve;
- Image 2 generation, reference edit, rejection, regeneration, and version acceptance;
- restart persistence and interrupted-run recovery;
- usage summary and Admin reconciliation;
- mobile sidebar default-closed behavior, modal opacity, focus trap, Escape close, hover/click states, and scroll fade effects;
- inspection that no API/Admin key appears in browser source, network response bodies, logs, or SQLite text fields.

- [ ] **Step 4: Update README with exact setup and runtime instructions**

Document:

```powershell
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -e ".\backend[test]"
Copy-Item backend\.env.example backend\.env
npm ci
start-agent-pilot.bat
```

Explain the two key types, local data directories, backup procedure (copy `backend/data` while the app is stopped), supported models, confirmation rule, and how to reset only the pilot database without touching uploaded source files.

- [ ] **Step 5: Run the complete automated verification**

Run: `npm run check`

Expected: all frontend tests pass, Vite production build passes, and all backend tests pass with fake OpenAI clients and no real network calls.

- [ ] **Step 6: Run the manual internal trial smoke test**

Start `start-agent-pilot.bat`, open `http://127.0.0.1:8131/#/dashboard`, and execute every item in `verification/AGENT_PILOT_CHECKLIST.md`. Record the date, operator, selected model, task id, result, and observed usage for each trial row. Do not mark the pilot ready if any confirmation bypass, key leak, persistence failure, or missing usage record is found.

## Final Definition of Done

- One FastAPI process reliably serves both `/api` and the compiled React UI on `127.0.0.1:8131`.
- The homepage contains a usable Agent chat workbench without regressing existing dashboard/scenario interactions.
- Luna, Terra, and Sol are manually selectable, and model comparison preserves identical context.
- All eight named pilot skills are registered; at least four text skills plus Image 2 complete the manual acceptance workflow.
- Every OpenAI call produces a success/failure usage record tied to task/run/skill/conversation context.
- Real uploads have server validation, true progress, cancellation, and safe storage.
- Gated actions can leave `pending` only through explicit versioned approve/reject API calls; chat text cannot release them.
- Image generations/edits retain prompt, settings, references, attempts, usage, versions, and accepted state.
- SQLite data, audit logs, tasks, conversations, confirmations, files, and usage survive restart.
- Local estimates are clearly distinguished from official Usage/Costs reconciliation.
- `npm run check` passes and the dated manual checklist has no critical failures.

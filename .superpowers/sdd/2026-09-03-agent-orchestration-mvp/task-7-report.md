# Task 7 report — Agent API and controlled resume

## Delivered

- Added `POST /api/conversations/{conversation_id}/agent/messages` with the exact
  top-level response envelope: `user`, `assistant`, `task`, `current_step`,
  `confirmation`, and `actions`.
- Persisted the user turn and committed it before Agent orchestration.  Each
  successful Agent turn persists a structured assistant message containing
  `type`, `text`, `task_id`, `task_status`, `step`, `structured`, and a
  confirmation only when one exists.
- Added `POST /api/tasks/{task_id}/resume`.  It is fail-closed by current user,
  permits only `queued`, `needs_attention`, and `interrupted`, returns 409 for
  `waiting_confirmation`, and delegates every allowed call to
  `AgentOrchestrator.resume`.
- Registered the new router without changing legacy `/messages` behavior.
- Added request validation for Agent turns and deterministic UI actions for
  information requests, confirmation approve/reject, and permitted resume.
- Normalized text-step state input to the same validated business payload held
  in `SkillRun` evidence.  This fixes a real resume failure where a completed
  step could otherwise fail exact evidence validation merely because transient
  workflow context had been retained in Agent state.
- Made message timestamps monotonic within a database session so SQLite
  timestamp ties cannot reorder a just-saved user message behind its assistant
  response.

## TDD evidence

- RED: the initial API contract test failed as expected with
  `POST /api/conversations/.../agent/messages` returning 404 (`1 failed`).
- GREEN: after routing and serialization, the initial contract/persistence test
  passed (`1 passed`).
- Additional contract tests exposed three issues: confirmation serialization
  contained a raw datetime, unknown intent was rendered as a result, and the
  image fixture was incomplete.  The first two were fixed in production code;
  the fixture was corrected.  Result: `4 passed`.
- Resume-status coverage then reproduced a real invalid-state failure: completed
  text-step state did not equal its durable SkillRun business-input evidence.
  State normalization was added, and the focused Agent API suite passed:
  `7 passed in 5.76s`.
- A related regression run initially exposed random user/assistant ordering on
  timestamp ties.  Monotonic message timestamps fixed it.  Relevant regression
  suite: `67 passed in 24.57s`.

## Verification

```text
python -m pytest tests/test_agent_api.py -q
7 passed in 5.76s

python -m pytest tests/test_conversations.py tests/test_agent_api.py \
  tests/test_agent_orchestrator.py tests/test_agent_confirmations.py \
  tests/test_agent_images.py tests/test_security_and_recovery.py -q
67 passed in 24.57s

python -m pytest -q
123 passed in 63.04s

python -m compileall app
exit 0
```

## Constraints observed

- Tests use only deterministic dependency fakes; no Ark/model/image provider
  call was made.
- No frontend, recovery, or usage-surface work was added.
- Foreign conversations and tasks return 404 before orchestration, so another
  user's resource existence is not leaked.

## Remaining concern

No known Task 7 blocker.  An image task can reach its confirmation safely with
no image client configured; actual approved image generation still requires the
existing configured image client, as intended.

## Fix round 1 — review findings

### Delivered

- Taskless Agent clarification turns now always persist and return a structured
  assistant message.  The message retains nullable `task_id`/`task_status`
  fields when no scoped context exists.
- When a taskless result occurs, the API re-queries pending confirmations by the
  current conversation and current user.  It attaches a task and confirmation
  only when exactly one scoped pending confirmation exists; zero or multiple
  candidates leave both context fields null.
- Agent API task serialization now projects persisted `error_json` into fixed,
  status-based safe messages.  Raw stored diagnostics remain unchanged for
  audit/recovery, but are not exposed from Agent message or resume responses.

### TDD evidence

- RED: added API probes for a vague reply with one consequential confirmation,
  a failed missing-information extraction, and a task error containing
  `fake-secret-123`, `ark.internal.example`, and a private request payload.
  All failed as expected: taskless turns returned `assistant: null`, and the
  raw task error was returned unchanged (`3 failed, 7 passed`).
- GREEN: added uniquely scoped context resolution, taskless assistant
  persistence, and safe task-error projection.  Focused API suite:
  `11 passed in 8.64s`.
- Added a safety case for two pending confirmations in one conversation; it
  persists the clarification but attaches neither arbitrary task nor
  confirmation.

### Verification

```text
python -m pytest tests/test_agent_api.py -q
11 passed in 8.64s

python -m pytest tests/test_agent_api.py tests/test_agent_orchestrator.py \
  tests/test_agent_confirmations.py tests/test_agent_images.py \
  tests/test_conversations.py tests/test_security_and_recovery.py -q
71 passed in 30.80s

python -m pytest -q
127 passed in 48.87s

python -m compileall app
exit 0
```

No Ark or paid-provider call was made.

## Asset-plan contract extension

### Delivered

- Added `asset_plan` to the safe Agent state and structured assistant/history
  projection.  It preserves the existing ImageAssetBoard group shape:
  `main_images`, `detail_images`, and `sku_images`.
- Each slot is an explicit allow-list of `slot_key`, `category`, `purpose`,
  `source_strategy`, and `prompt_brief`.  Source strategies are restricted to
  the registered plan values.
- Projection reads only the current persisted completed `product_asset_plan`
  step, is recomputed per turn, and returns `null` for taskless or no-plan
  turns; it never carries an earlier plan into a later clarification.
- Stored-file identifiers/paths/content, base64 data, provider identifiers,
  raw task input/output/error, validation artifacts, internal hosts, and
  diagnostics remain excluded.  Legacy task APIs are unchanged.

### TDD evidence

- RED: product asset API/history, taskless resolved image-confirmation, and
  taskless no-plan tests all lacked `asset_plan` (`3 failed, 10 passed`).
- GREEN: added the minimal asset-plan projection.  The focused Agent API suite
  passed: `13 passed in 8.47s`.
- The taskless image-context probe injects reference-file IDs, filesystem path,
  base64, provider response ID, and diagnostics URL into the stored plan.  It
  verifies only the five allow-listed fields appear in both response and
  persisted assistant history.

### Verification

```text
python -m pytest tests/test_agent_api.py -q
13 passed in 8.47s

python -m pytest -q
129 passed in 85.75s

python -m compileall app
exit 0
```

No Ark or paid-provider call was made.

## Fix round 2 — review findings

### Delivered

- Resolved taskless confirmation context now drives all Agent-visible state:
  top-level `current_step`, persisted assistant `step`, structured workflow key,
  and structured Agent state are read from the single scoped pending task.
- Added safe Agent-state and step summaries.  They retain workflow, cursor,
  missing-field names, step count, and allow-listed step metadata while
  excluding entities, step input/output, and idempotency/audit payloads.
- Replaced generic task serialization in Agent responses with a dedicated
  allow-listed projection: identity, conversation, title, status, timestamps,
  safe workflow/state summary, and the fixed safe error projection only.
  Generic `input_json`, `output_json`, and `error_json` remain server-side and
  legacy task APIs are unchanged.

### TDD evidence

- RED: a taskless vague response against a pending image confirmation returned
  `current_step: null`; a failed-information probe returned generic `input`,
  `output`, and diagnostics.  New tests failed as expected (`2 failed,
  11 passed`).
- GREEN: context-derived state summaries and the dedicated allow-list made the
  focused Agent API suite pass: `13 passed in 7.55s`.
- The invalid-extraction probe places a fake secret, `input_value`, diagnostics
  URL, internal host, provider detail, and raw exception in persisted task
  state.  It asserts every value is absent from both API response and persisted
  assistant history, while the server-side task state remains available for
  audit/recovery.

### Verification

```text
python -m pytest tests/test_agent_api.py -q
13 passed in 7.55s

python -m pytest tests/test_agent_api.py tests/test_agent_orchestrator.py \
  tests/test_agent_confirmations.py tests/test_agent_images.py \
  tests/test_conversations.py tests/test_security_and_recovery.py -q
73 passed in 24.66s

python -m pytest -q
129 passed in 41.26s

python -m compileall app
exit 0
```

No Ark or paid-provider call was made.

## Asset-plan extension fix round 1 — confirmation projection

### Delivered

- Replaced the Agent route's two uses of the legacy generic confirmation
  serializer with a dedicated allow-listed confirmation-card projection.
- Agent response and persisted assistant history now contain only the opaque
  confirmation ID, action type, risk level, summary, status, version, missing
  field names, and expiry. Raw confirmation `payload`, task IDs, resolution
  audit fields, and creation timestamps remain server-side.
- Stored confirmation/audit records and every legacy `/confirmations` API
  response are unchanged.

### TDD evidence

- RED: a scoped, pending `generate_paid_assets` confirmation with a real image
  execution-shaped payload leaked its payload and audit fields through both
  Agent response and persisted assistant history (`1 failed, 12 passed`).
- GREEN: the focused Agent API suite passed after the dedicated projection was
  used at both Agent serialization points (`13 passed in 16.21s`).
- The regression payload includes a file ID, base64 data, provider response
  ID, diagnostics host, and execution idempotency keys; the test asserts every
  sensitive value and key is absent from the Agent response and history.

### Verification

```text
.venv\\Scripts\\python.exe -m pytest tests/test_agent_api.py -q
13 passed in 16.21s

.venv\\Scripts\\python.exe -m pytest tests/test_agent_api.py \
  tests/test_agent_orchestrator.py tests/test_agent_confirmations.py \
  tests/test_agent_images.py tests/test_conversations.py \
  tests/test_security_and_recovery.py -q
73 passed in 32.46s

.venv\\Scripts\\python.exe -m pytest -q
129 passed in 50.48s

.venv\\Scripts\\python.exe -m compileall app
exit 0
```

No Ark or paid-provider call was made.

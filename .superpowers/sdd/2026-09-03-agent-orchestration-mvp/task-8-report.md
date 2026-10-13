# Task 8 report — React Agent Workbench integration

## Delivered

- Added `sendAgentMessage(conversationId, payload)` and `resumeTask(taskId)` to
  the browser API client.  Ordinary chat and model comparison still use their
  existing endpoints.
- Added the pure `reduceAgentTurn` state reducer and persisted-workspace state
  reconstruction from the latest structured assistant message.  The hook now
  exposes `activeTask`, `currentStep`, `pendingConfirmation`, and
  `agentActions`, and refreshes both conversation detail and history after
  every Agent turn.
- Agent sends now use the Task 7 controlled Agent endpoint.  Approval waits for
  the confirmation endpoint response, then resumes only through the controlled
  task-resume endpoint; there is no optimistic completion state.  Rejection
  refreshes the active confirmation state from the server.
- Added exactly six explicit structured card variants: `status`, `question`,
  `result`, `confirmation`, `error`, and `handoff`.  Unknown types render as
  escaped text in a safe fallback card; no model HTML is rendered.
- Confirmation cards now have one `批准并继续` primary action plus `修改信息` and
  `拒绝`.  Information requests focus the composer and display missing-field
  guidance instead of approving.
- Kept the centered empty state, voice transcription, conversation history, and
  model comparison.  Added an always-visible task status above the sticky
  composer and retained the responsive mobile history drawer behavior.
- Changed the image asset board to a read-only server-record view.  Paid image
  generation and adoption are requested through the Agent conversation so the
  backend confirmation gate remains authoritative.

## TDD evidence

- RED: `sendAgentMessage`, `resumeTask`, reducer, and safe-card tests initially
  failed because the methods, reducer module, and structured-card rendering did
  not exist.
- GREEN: the focused frontend tests passed after the smallest client, reducer,
  hook, and rendering changes: `15 passed`.
- RED: the asset-board safety test initially found direct `生成一个新版本` and
  `采用此版本` controls.  The board was then made read-only; the same focused
  suite passed with the server-confirmed-action assertion.

## Verification

```text
npm test
45 passed, 0 failed, 0 cancelled

npm run build
exit 0
```

The full test run emitted pre-existing concurrent Vite SSR websocket-port
warnings (`Port 24678 is already in use`) while all tests still completed
successfully.  No Ark/model/image provider call was made.

## Fix round 1 blocker

Task 8 fix round 1 cannot safely implement the required Agent-API-shaped
asset-board rendering without a Task 7 contract extension.  The documented
Task 7 `_state_projection` allow-list returns only workflow metadata,
missing-field names, and per-step `step_key`, `skill_name`, and `status`.
`persist_assistant_turn` stores that same projection in `content.structured`.
It deliberately excludes the completed `product_asset_plan` output, including
the required `main_images`, `detail_images`, `sku_images`, `purpose`,
`source_strategy`, and `prompt_brief` slot data.

Using the old top-level `skill_name` or manufacturing plan props would invent a
client contract and violate the Task 8 brief.  A narrow, non-sensitive Task 7
safe projection such as `structured.asset_plan` is required before the
ImageAssetBoard can map a real Agent history message.  Per the brief's stop
rule, no fix-round production or test changes were made.

## Fix round 1 — review findings resolved

- History reconstruction now reads the latest structured assistant turn even
  when it is taskless.  A taskless clarification explicitly clears older task,
  step, confirmation, and action state.
- The asset board now maps only the reviewed Task 7 safe contract:
  `assistant.content.structured.asset_plan` together with that same message's
  `task_id`.  It no longer reads obsolete top-level Skill metadata.
- Repeated historical copies of one pending confirmation render transcript
  cards, but only the newest matching message receives the single live action
  set.
- The approval control has a dedicated mobile-safe class, retains its visible
  `批准并继续` label, and overrides the generic compact mobile text-hiding rule.
- Approval uses a helper that always refreshes the authoritative conversation
  and history after the server has approved, including when controlled resume
  fails.  The refreshed confirmation status removes stale approval actions.

### Fix-round TDD evidence

- RED: six focused tests failed against the prior implementation: taskless
  history retained old state, no safe asset-plan mapper existed, duplicate
  cards had two action sets, the approval control had no mobile-safe class, and
  the approve/resume helper did not exist.
- GREEN: `node --test tests/agentConversationState.test.mjs
  tests/agentMessageRendering.test.mjs` completed with `13 passed`.

### Fix-round verification

```text
npm test
51 passed, 0 failed, 0 cancelled

npm run build
exit 0
```

No real model or image provider call was made.  The full test runner retains
the existing parallel Vite SSR websocket-port warnings while exiting
successfully.

## Fix round 2 — final confirmation contract

- Replaced the unsafe `confirmation.task_id` resume target with the current
  authoritative `activeTask.id`.  The Agent confirmation projection intentionally
  contains only its opaque ID and safe summary, so task linkage remains in the
  separately allow-listed task state.
- If approval succeeds while no active task ID is available, the client does
  not call resume.  It refreshes authoritative conversation/history state and
  surfaces the fixed safe message: `确认已提交，但当前任务状态不可用，请刷新后重试。`.
- Resume failure continues to refresh authoritative state in all cases, so an
  approved confirmation cannot remain as a stale clickable action.

### Fix-round TDD evidence

- RED: an Agent-shaped confirmation without `task_id` produced
  `resume:undefined`, and the missing-active-task case attempted a resume
  instead of returning an error.
- GREEN: replacement tests passed with the active task ID and with the guarded
  no-resume branch.  Focused frontend verification: `22 passed`.

### Fix-round verification

```text
npm test
52 passed, 0 failed, 0 cancelled

npm run build
exit 0
```

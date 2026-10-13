# SDD ledger — plan: docs/superpowers/plans/2026-09-03-agent-orchestration-mvp.md

Spec: docs/superpowers/specs/2026-09-03-agent-orchestration-design.md

Ruling: The workspace is not a Git repository and Bash is unavailable, so the standard SDD worktree, brief, and diff-package scripts cannot run. Work proceeds serially in the shared workspace with per-task briefs/reports, reviewer inspection of named files, focused tests, and full-suite checkpoints. Cost if wrong: no commit-level rollback and weaker machine-generated diff provenance; serialized implementers and independent reviews reduce overlap risk.

## Pre-flight dependency and consistency scan

| Tasks | Producer / consumer or shared surface | Finding |
| --- | --- | --- |
| 1 | Owns user-scoped Task repository/API behavior | Internally consistent; tests exercise real API boundaries. |
| 2 | Produces workflow schemas and registry | Internally consistent; definitions are deterministic and validate Skill names. |
| 3 | Produces `SkillExecutor.execute_in_task` | Internally consistent; standalone compatibility is explicit. |
| 4 | Produces `AgentOrchestrator` | Internally consistent; depends on Tasks 2 and 3. |
| 5 | Produces confirmation command and missing-field behavior | Internally consistent; exact commands match global constraints. |
| 6 | Produces gated image handler | Internally consistent; all paid-call tests use fakes. |
| 7 | Produces Agent and resume APIs | Internally consistent; depends on Tasks 1, 4, 5, and 6. |
| 8 | Produces React client integration | Internally consistent; consumes Task 7 response contract. |
| 9 | Produces recovery and usage integration | Internally consistent; consumes Tasks 4 and 6 persisted states. |
| 10 | Produces whole-system verification | Internally consistent; consumes all earlier tasks and requires approval before fresh paid calls. |
| 1 ↔ 3 | `backend/app/repositories/tasks.py` | Task 1 adds ownership lookup; Task 3 adds same-task execution support. No signature conflict. |
| 1 ↔ 4 | `backend/app/repositories/tasks.py` | Task 4 consumes scoped task access from Task 1. Ordered dependency. |
| 1 ↔ 5 | confirmation repository and gate | Task 1 establishes ownership contract; Task 5 adds pending-turn behavior through it. Ordered dependency. |
| 1 ↔ 6 | image API/service ownership | Task 6 consumes ownership checks and must not bypass them. Ordered dependency. |
| 1 ↔ 7 | task and confirmation APIs | Task 7 reuses the scoped API helpers rather than duplicating lookup logic. Ordered dependency. |
| 2 ↔ 4 | workflow schemas/registry | Exact producer-consumer relationship; no naming mismatch found. |
| 2 ↔ 6 | `workflow_registry.py` | Task 6 extends the registered image step without changing existing workflow keys. |
| 3 ↔ 4 | `SkillExecutor.execute_in_task` | Task 4 consumes the exact signature produced by Task 3. |
| 3 ↔ 6 | dedicated image Skill | Task 3 rejects non-text handlers; Task 6 supplies the separate image path. Complementary behavior. |
| 4 ↔ 5 | `agent_orchestrator.py` | Task 5 extends pending-turn behavior after Task 4 core exists. |
| 4 ↔ 6 | `agent_orchestrator.py` | Task 6 adds image execution after deterministic loop/idempotency exists. |
| 4 ↔ 7 | `AgentTurnResult` | Task 7 serializes the result produced by Task 4. |
| 4 ↔ 9 | persisted `agent_state` | Task 9 consumes the state contract and must not invent another persistence format. |
| 5 ↔ 7 | confirmation commands and Agent API | Task 7 exposes Task 5 behavior through the Agent message route. |
| 5 ↔ 8 | confirmation response and UI card | Task 8 consumes server truth; no optimistic approval. |
| 6 ↔ 8 | image output and asset board | Task 8 consumes pending image versions and does not auto-accept. |
| 6 ↔ 9 | `possibly_billed` state | Task 9 recovery must preserve the exact state emitted by Task 6. |
| 7 ↔ 8 | Agent HTTP contract | Endpoint names and response fields match exactly. |
| 7 ↔ 9 | resume API and recovery | Recovery decisions remain inside orchestrator; API does not bypass them. |
| 8 ↔ 10 | browser-visible states | Task 10 verifies the six structured card types and sticky composer. |
| 9 ↔ 10 | recovery/audit/usage | Task 10 verifies full suites; no real Ark call in automation. |

Pre-flight verdict: dependency order 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 is valid. No spec conflict requires changing the approved design.

Task 1: fix round 1/5 (6 addressed, 0 open — ownership validation order; scoped confirmation creation; fail-closed identity; confirmation coverage; pre-call image guard; file ownership; no git commits)
Task 1: complete (no git commits, review clean; focused verification 23 passed)

Task 2: complete (no git commits, review clean; focused verification 6 passed, backend regression 66 passed)

Task 3: minor (deferred): Add a direct execute_in_task failure-path test proving the failed SkillRun does not finish the parent TaskRun.
Task 3: complete (no git commits, review clean with 1 deferred minor; focused verification 8 passed, backend regression 68 passed)

Task 4: Ruling: Fix round may modify `skill_registry.py` and `workflow_registry.py` in addition to Task 4's named files because atomic execution and ambiguity safety require changing the producer interfaces from Tasks 2–3. Cost if wrong: broader regression surface; mitigate with focused upstream tests plus the full backend suite.
Task 4: Ruling: Do not add a new database column/migration in this MVP. Persist the stable step/idempotency state before any external call, remove nested commits from `execute_in_task`, atomically persist output/state/run completion afterward, and convert an interrupted in-flight external step to `possibly_billed`/`needs_attention` instead of replaying it. Cost if wrong: an interrupted result may require manual regeneration and cannot be automatically recovered, but duplicate paid execution is prevented.
Task 4: fix round 1/5 (5 addressed, 2 open — intent pre-call barrier; one-to-one completed-step evidence; no git commits)
Task 4: Ruling: Create a provisional internal Task/TaskRun and persist an intent in-flight barrier before Mini intent extraction; use a stable request fingerprint only to detect an existing open in-flight attempt. Ambiguous/invalid requests retain an internal audit task rather than deleting evidence. Cost if wrong: task storage and later list filtering are slightly more complex, but crashes cannot silently replay the paid intent call.
Task 4: Ruling: Store step_key, idempotency_key, and skill_version as reserved Agent execution metadata inside `SkillRun.input_json`, while sending only validated business input to the model. Completed-step validation requires exactly one matching evidence record. Cost if wrong: JSON evidence lookup is slower than an indexed column at large scale, but avoids an unsafe schema change in the current SQLite MVP.
Task 4: fix round 2/5 (0 addressed, 2 open — concurrent intent barrier race; conflicting-output identity evidence; no git commits)
Task 4: Ruling: Use a deterministic provisional Task primary key derived from user, conversation, request fingerprint, and the next terminal-attempt ordinal. Concurrent inserts for the same open attempt race on the primary-key uniqueness boundary; the loser rolls back and reuses the winner without calling Mini. Cost if wrong: retry logic is more complex and depends on database PK uniqueness, but works without a schema migration and still permits a later intentional repeat after a terminal attempt.
Task 4: Ruling: Completed evidence uniqueness is evaluated by execution identity first (`step_key`, idempotency key, Skill name/version, business input). Exactly one identity record must exist; only then may its output be compared with AgentState. Cost if wrong: duplicate historical evidence causes a fail-closed task instead of automatic recovery.
Task 4: fix round 3/5 (1 addressed, 1 open — conflicting-output evidence fixed; delayed-ordinal concurrent intent race remains; no git commits)
Task 4: Ruling: Capture both an existing open intent attempt and the next terminal-attempt ordinal in the initial admission snapshot, before any request can be delayed behind another caller. A request that initially observes no attempt keeps that captured ordinal when constructing its deterministic Task ID; it must not rescan terminal attempts after a competing request finishes. A genuinely later request whose initial snapshot observes the terminal attempt advances the ordinal. Cost if wrong: the admission snapshot becomes part of the idempotency protocol, but this preserves both concurrent deduplication and intentional later same-text retries without a schema migration.
Task 4: fix round 4/5 (1 addressed, 0 open — delayed-ordinal concurrent intent race closed; no git commits)
Task 4: complete (no git commits, review clean; delayed concurrency 10/10, orchestrator 31 passed, backend regression 102 passed)
Task 5: fix round 1/5 (0 addressed, 2 open — literal rejection must precede information extraction; extracted field types need schema validation; no git commits)
Task 5: Ruling: Parse exact confirmation commands before dispatching by confirmation action type. `拒绝执行：<reason>` always rejects the one uniquely scoped pending confirmation and must never reach Mini. Ordinary non-command text may enter `provide_information` extraction. Cost if wrong: an explicit human rejection could otherwise be reinterpreted by a model as business data and execute the task.
Task 5: Ruling: Validate extracted values against the registered workflow/Skill input schema for the named missing fields before merging any value. Reject wrong shapes/types and keep the task waiting for corrected information; do not rely on truthiness. Cost if wrong: arbitrary model JSON can contaminate AgentState and reach downstream Skills.
Task 5: fix round 1/5 (2 addressed, 0 open — rejection precedence and schema validation; no git commits)
Task 5: complete (no git commits, review clean; focused 10 passed, Task 4 regression 31 passed, backend regression 107 passed)
Task 6: fix round 1/5 (0 addressed, 3 open — post-response replay, concurrent approval/resume double charge, cross-user reference disclosure; no git commits)
Task 6: Ruling: Persist a deterministic per-task/run/step/slot execution claim before any provider call. The database uniqueness boundary is authoritative: only the claim creator may call the provider; concurrent/stale resumptions must reuse terminal evidence or fail closed on an in-flight claim. Cost if wrong: a crash after claiming but before sending may create a false-positive `possibly_billed`, accepted to prevent duplicate charges without a migration.
Task 6: Ruling: Once the image provider returns, every subsequent validation, evidence update, file handling, and flush failure is post-response uncertainty and must map to `possibly_billed`/`needs_attention`; it can never become `failed_retryable`. Cost if wrong: some locally recoverable failures require manual repair, but no paid call is replayed.
Task 6: Ruling: Before a paid call, require both `Task.user_id == actor_id` and every referenced `StoredFile.user_id == actor_id`; fail before encoding or provider submission. Cost if wrong: cross-tenant private files could be disclosed to an external provider.
Task 6: fix round 1/5 (2 addressed, 1 open — concurrent claim and file ownership fixed; provider-response boundary still excludes response attribute access; no git commits)
Task 6: Ruling: The authoritative response-received boundary lives inside `ImageService.generate`: immediately after the provider await returns an object, every operation including `response.id` access, output normalization, file persistence, and database writes must be inside a post-response exception wrapper that raises the non-retryable uncertainty signal. Cost if wrong: a malformed/lazy provider response can be charged yet classified retryable.
Task 6: fix round 2/5 (1 addressed, 0 open — complete post-response uncertainty boundary; no git commits)
Task 6: complete (no git commits, review clean; focused 16 passed, Task 4/5 regression 36 passed, backend regression 116 passed)
Task 7: fix round 1/5 (0 addressed, 2 open — taskless clarification persistence/context; raw internal error disclosure; no git commits)
Task 7: Ruling: Every Agent message turn must persist and return an assistant message, including taskless clarification/failed-information results. When no result task is present, attach only the uniquely scoped pending confirmation/task context for the same user and conversation if it exists; otherwise return null context. Cost if wrong: chat history can have a user turn with no answer and users lose their active confirmation context.
Task 7: Ruling: Agent API task serialization must never expose raw `error_json` or exception strings. Keep diagnostics persisted for audit/recovery, but expose a fixed safe error code/message projection in Agent responses. Cost if wrong: provider tokens, internal hosts, or sensitive payload fragments can reach the browser.
Task 7: fix round 1/5 (0 addressed, 2 open — resolved taskless context not used for current step/structured state; Agent task input still leaks extraction diagnostics; no git commits)
Task 7: Ruling: When taskless context resolves a unique task, use that resolved task consistently for every public field (`current_step`, assistant content step, structured workflow/state) rather than only task/confirmation/actions. Cost if wrong: clients receive internally contradictory card state and cannot render the active pending action reliably.
Task 7: Ruling: Agent API uses a dedicated allow-listed Task projection, not generic `serialize_task`. Exclude raw input/output/error diagnostic blobs; expose only stable task identity/status and explicitly safe workflow/state summaries needed by the Agent UI. Cost if wrong: model validation artifacts, user values, provider details, or errors in `input_json` can leak through an apparently safe error field.
Task 7: fix round 2/5 (2 addressed, 0 open — resolved context completeness and strict public Task allow-list; no git commits)
Task 7: complete (no git commits, review clean; focused 13 passed, related 73 passed, backend regression 129 passed)
Task 8: fix round 1/5 (0 addressed, 5 open — taskless refresh stale state; Agent-contract image board mapping; duplicate historical confirmation actions; mobile blank approval; resume-failure stale action; no git commits)
Task 8: Ruling: History reconstruction is based on the newest structured assistant Agent turn regardless of task_id. A newest taskless turn explicitly clears task/step/confirmation/actions rather than resurrecting an older task. Cost if wrong: UI contradicts server state after clarification/rejection.
Task 8: Ruling: Render at most one live confirmation action set: attach controls only to the latest matching historical confirmation message; earlier copies are transcript/status-only. Cost if wrong: users can initiate duplicate or confusing confirmation clicks.
Task 8: Ruling: Mobile approval must retain a visible text label or accessible icon+label; do not apply generic compact text-hiding styles to consequential confirmation controls. Cost if wrong: users cannot understand or perform required human approval on mobile.
Task 8: Ruling: After approval, always refresh/reconstruct authoritative history on resume success or failure; an approved confirmation must not remain clickable after a failed resume. Cost if wrong: stale UI invites repeated actions.
Task 8: Ruling: Consume product asset plan data only from Task 7's documented `structured`/safe task state, not obsolete top-level Skill metadata. If the safe contract lacks a needed non-sensitive plan field, prove it with a test and request a narrowly scoped Task 7 contract extension rather than fabricating data.
Task 8: temporary integration blocker (verified): Task 7 safe structured projection omits all product asset-plan slots, while `ImageAssetBoard` needs slots. Task 8 code is intentionally unchanged until a safe, scoped contract extension is delivered.
Task 8: fix round 1/5 (4 addressed, 1 open — confirmation-safe projection omits task_id but frontend resumes from confirmation instead of active safe task; no git commits)
Task 8: Ruling: Confirmation summaries remain task-ID-free. The frontend must derive the resume target from the authoritative active task state (`activeTask.id`) and require a non-empty task ID before calling resume. Cost if wrong: adding task linkage to confirmation would weaken the compact confirmation contract; using it implicitly currently causes `/api/tasks/undefined/resume`.
Task 8: fix round 2/5 (1 addressed, 0 open — resume from active safe task ID; no git commits)
Task 8: complete (no git commits, review clean; frontend 52 passed and production build passed)
Task 9: fix round 1/5 (0 addressed, 2 open — expired confirmation strands waiting task; usage cross-link attribution fail-open; no git commits)
Task 9: Ruling: Recovery of an expired Agent confirmation sets its owning Task to `needs_attention` with a safe stored reason and audit event; it must not auto-renew confirmation, resume, or replay the gated step. Cost if wrong: automatic renewal could bypass a human decision; leaving waiting_confirmation strands the task forever.
Task 9: Ruling: Usage joins are fail-closed. Include ModelCall/ImageCall in task/Skill groups only if every supplied Task, TaskRun, and SkillRun reference forms one consistent ownership chain to the current user; inconsistent or missing links are excluded (or explicitly unassigned only with no foreign labels). Cost if wrong: malformed/corrupt references can leak another tenant's Skill names and misattribute costs.
Task 9: fix round 1/5 (2 addressed, 0 open — expired confirmation manual attention; fail-closed usage joins; no git commits)
Task 9: complete (review clean; focused 19 passed, backend regression 137 passed)
Task 10: automated verification complete (no real model/image calls by explicit quota constraint; manual paid-image acceptance intentionally not executed)
Task 7 extension ruling: Expose an allow-listed `asset_plan` only for the current user's Agent structured/history response: slot key, category/purpose, source strategy, and prompt brief. Never include StoredFile IDs/paths/content, base64, provider identifiers, raw input/output/error blobs, or diagnostics. Cost if wrong: the frontend would otherwise either fabricate an asset board or need an unsafe generic Task payload.
Task 7 extension: fix round 1/5 (0 addressed, 1 open — Agent confirmation serialization leaks raw payload; no git commits)
Task 7 extension ruling: Agent confirmation responses/history use a dedicated allow-listed summary, never generic confirmation `payload`. Expose only action type, safe human-readable summary/impact/cost/expiry/version and opaque confirmation ID/status where needed for UI actions. Exclude file IDs/paths/content, base64, idempotency keys, provider IDs, diagnostics, raw request data. Cost if wrong: image confirmation cards bypass Task/asset-plan redaction.
Task 7 asset-plan extension: fix round 1/5 (1 addressed, 0 open — safe Agent confirmation projection; no git commits)
Task 7 asset-plan extension: complete (review clean; focused 13 passed, backend regression 129 passed, scoped security/legacy 34 passed)

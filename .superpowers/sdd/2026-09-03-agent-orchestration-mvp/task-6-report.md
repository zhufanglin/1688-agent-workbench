# Task 6 report — gated, resumable paid image generation

## Status

Implemented the paid image step as a dedicated, one-slot Agent path. A planned
slot is normalized before the confirmation is shown; no image or text-model
call occurs before approval. Exact approval only moves the Task to `queued`.
A later controlled `resume(...)` consumes the one matching approval, persists
the waiting step back to executable state, writes the pre-call `running`
barrier, and calls the fake image provider exactly once.

Generated records retain `accepted=False` and `review_status="pending"`. The
step output contains the durable `ImageCall` ID and slot idempotency key, while
the image SkillRun carries the existing Agent execution identity metadata.
Completed and `possibly_billed` steps are not replayed.

No Ark or paid API was called. All image calls in tests use local fakes. No HTTP
route, frontend, database migration, subagent, or reviewer was added.

## Files

- `backend/app/services/agent_image_handler.py`
  - Added planned-slot input normalization and stable per-slot idempotency.
  - Requires one user-owned, exact `generate_paid_assets` approval matching the
    task, step, step input, and idempotency key.
  - Consumes the approval on controlled resume and records the consumption in
    the confirmation payload.
  - Creates the image SkillRun directly and calls `ImageService`; it never
    enters `SkillExecutor.execute_in_task(...)` or the text model path.
  - Distinguishes exhausted pre-response errors from response-received errors.
- `backend/app/services/agent_orchestrator.py`
  - Exact chat approval now returns the queued Task without executing it.
  - Controlled resume requeues an approved waiting image step, persists the
    pre-call barrier, dispatches the dedicated handler, and completes one slot.
  - Completed resume is idempotent; `possibly_billed` remains fail-closed.
  - Response-received/local-persistence failures rollback to the durable
    barrier, then persist step `possibly_billed`, Task `needs_attention`, and
    interrupted TaskRun state.
- `backend/app/services/image_service.py`
  - Links Agent-generated ImageCalls to their TaskRun via an internal keyword,
    without exposing TaskRun IDs in the public request schema.
  - Wraps every failure after a provider response in
    `ImageResponsePersistenceError`; these failures never enter retry logic.
  - Retains the existing retry policy only around provider calls before a
    response.
- `backend/tests/test_agent_images.py`
  - Added five fake-backed orchestration tests for no-confirmation/no-charge,
    queued approval plus controlled resume, handler bypass rejection,
    post-response persistence failure/no replay, and explicit transient retry.
- `backend/tests/test_images.py`
  - Tightened malformed-response coverage to assert the post-response failure
    classification while preserving the no-output assertions.

`backend/app/services/workflow_registry.py` required no code change: Task 2
already registered the allow-listed `product_asset_workflow` with the singular
`generate-product-image` / `product_image_generate` step consumed here.

## TDD evidence

1. Red — planned-slot confirmation:
   `pytest tests\test_agent_images.py::test_image_workflow_pauses_on_one_planned_slot_without_charge -q`
   failed because the confirmation exposed the raw aggregate Agent payload
   instead of one normalized `main-1` request and stable slot key.
2. Green — same command: `1 passed in 1.08s` after dedicated slot preparation.
3. Red — approved one-slot execution:
   `pytest tests\test_agent_images.py::test_approved_image_confirmation_is_consumed_on_resume_exactly_once -q`
   failed with image request count `0 != 1`; the waiting step was never requeued.
4. Green — same command: `1 passed in 2.60s` after queued-only approval,
   controlled consumption/requeue, dedicated execution, evidence persistence,
   and completed-resume idempotency.
5. Red — post-response persistence failure:
   `pytest tests\test_agent_images.py::test_response_received_then_local_persistence_failure_is_never_replayed -q`
   failed because the step became `failed_retryable` instead of
   `possibly_billed`.
6. Green — same command: `1 passed in 1.34s` after response-aware failure
   classification and durable-barrier recovery.
7. Red — exhausted transient pre-response call:
   `pytest tests\test_agent_images.py::test_pre_response_transient_failure_waits_for_explicit_retry -q`
   failed because its image SkillRun remained `running`.
8. Green — same command: `1 passed in 3.54s` after closing the pre-response
   SkillRun as failed and requiring explicit resume.

## Final verification

- Focused image suite:
  `python -m pytest tests\test_agent_images.py tests\test_images.py -q`
  → `12 passed in 5.69s`.
- Task 4/5 orchestration regressions:
  `python -m pytest tests\test_agent_orchestrator.py tests\test_agent_confirmations.py -q`
  → `36 passed in 14.29s`.
- Full backend:
  `python -m pytest -q`
  → `112 passed in 41.60s`.
- Compilation:
  `python -m compileall -q app tests`
  → exit code 0, no output.

## Concerns

- A process loss after the durable `running` barrier but before the provider
  request actually leaves the process is intentionally treated as
  `possibly_billed`. This can require manual attention even when no charge was
  made, but it preserves the stronger no-duplicate-charge invariant.
- If bytes are written to local storage and a later database flush fails, the
  database transaction is rolled back and automatic replay is blocked; the
  storage file may remain orphaned. Removing it automatically would be unsafe
  without knowing which local persistence boundary failed. A later recovery
  task can reconcile orphan files without replaying the paid call.

---

## Fix round 1 — review findings

### Root causes and fixes

1. **Post-response downstream failure was misclassified.** The guarded section
   in `AgentImageHandler.generate_step(...)` ended as soon as
   `ImageService.generate(...)` returned. Output-model validation and the final
   SkillRun update/flush therefore escaped as ordinary exceptions; a Pydantic
   validation error even entered the orchestrator's missing-information path.
   The response-received boundary now remains active through output validation,
   evidence update, and final flush. Every downstream exception is wrapped as
   `ImageResponsePersistenceError`, rolled back to the durable pre-call claim,
   and persisted as `possibly_billed` / `needs_attention` with no replay.

2. **Slot idempotency lacked a database claim.** The slot key existed only in
   JSON confirmation/state and the image SkillRun was merely flushed before the
   provider call. Two sessions holding stale approved state could both call.
   Each TaskRun attempt now creates and commits a deterministic UUIDv5
   `SkillRun.id` claim derived from Task, run attempt, step, and slot before the
   provider call. The primary-key uniqueness boundary selects one creator.
   Other resumptions reuse one completed claim or fail closed on an in-flight
   claim; failed pre-response claims permit only a later explicit TaskRun
   attempt. Image claim metadata is treated as reserved evidence metadata by
   the existing completed-step verifier.

3. **Reference lookup was unscoped.** `ImageService` checked only that a Task
   existed and loaded references using `session.get(StoredFile, id)`. It now
   requires the Task to belong to `actor_id`, resolves every reference through
   one `StoredFile.user_id == actor_id AND status == READY` query, verifies the
   full requested set, and only then reads or base64-encodes any file. Missing,
   deleted, or foreign references produce the same non-disclosing `LookupError`
   before the provider boundary.

No file outside the Task 6 implementation/tests/report allow-list was changed;
no schema migration, route, frontend, Ark call, subagent, or reviewer was used.

### TDD evidence

- Red — post-response output validation:
  `pytest tests\test_agent_images.py::test_output_validation_failure_after_response_is_never_retryable -q`
  → `1 failed`; after one fake provider response, the Task incorrectly became
  `waiting_confirmation` rather than `needs_attention`.
- Green — same command → `1 passed in 1.58s` after extending the response-aware
  boundary through output validation and the final SkillRun flush.
- Red — foreign reference:
  `pytest tests\test_images.py::test_image_generation_rejects_foreign_reference_before_provider_call -q`
  → `1 failed`; no `LookupError` was raised and the foreign bytes reached the
  fake provider.
- Green — same command → `1 passed in 3.92s` after task/reference ownership
  validation was moved ahead of every reference read and provider call.
- The first concurrency fixture initially passed because its ORM query refreshed
  the cached Task after the winner completed and therefore did not exercise the
  reported stale-state case. The corrected fixture retained a dirty stale
  snapshot and then produced the required red result:
  `pytest tests\test_agent_images.py::test_two_stale_resumes_share_one_deterministic_image_execution_claim -q`
  → `1 failed`, fake provider request count `2 != 1`.
- Green — same command → `1 passed in 1.55s` after the deterministic persisted
  SkillRun claim. Five independent pytest-process reruns all passed (1.42–1.65s).

### Fix-round verification

- Focused images:
  `python -m pytest tests\test_agent_images.py tests\test_images.py -q`
  → `15 passed in 6.98s`.
- Task 4/5 orchestration regressions:
  `python -m pytest tests\test_agent_orchestrator.py tests\test_agent_confirmations.py -q`
  → `36 passed in 13.09s`.
- Full backend:
  `python -m pytest -q`
  → `115 passed in 41.78s`.
- Compilation:
  `python -m compileall -q app tests`
  → exit code 0, no output.

### Remaining conservative behavior

- A committed running claim intentionally survives any process loss after the
  claim but before a request is sent. This can be a false-positive
  `possibly_billed`, accepted by the review ruling to prevent double charging.
- An in-flight competing resume does not interrupt the TaskRun that owns the
  winning claim. It returns fail-closed and lets the owner complete or later
  recovery classify that run.

---

## Fix round 2 — provider response attribute boundary

### Root cause and change

`ImageService.generate(...)` called the provider and then accessed
`response.id` before entering its post-response exception wrapper. A lazy or
malformed response whose `id` accessor raised `TimeoutError` therefore escaped
as a raw transient exception. Because the handler never received a completed
service result, it classified that exception as pre-response, closed the claim
as failed, and allowed an explicit retry.

The service now initializes only its safe fallback response ID before the
provider call. Immediately after `_call_images_with_retry(...)` returns a
response object, the post-response `try` begins. Latency calculation,
`response.id`, `response.data`, base64 decoding, format validation, file
persistence, usage normalization, ImageCall creation, and database flush are
all inside that authoritative boundary. Any failure in those operations raises
`ImageResponsePersistenceError`, preserving the committed running slot claim
and routing the Task to `possibly_billed` / `needs_attention` without replay.

The deterministic slot claim and pre-call Task/reference ownership checks were
not changed.

### TDD evidence

- Red:
  `python -m pytest tests\test_agent_images.py::test_response_id_accessor_failure_is_possibly_billed_and_never_replayed -q`
  → `1 failed in 2.16s`. The fake provider returned one response object, its
  `id` property raised `TimeoutError`, and the step incorrectly became
  `failed_retryable` rather than `possibly_billed`.
- Green: the same command → `1 passed in 1.31s`. The first resume made exactly
  one fake provider call and became `possibly_billed`; the repeated resume made
  no additional call.

### Fix-round verification

- Focused image tests:
  `python -m pytest tests\test_agent_images.py tests\test_images.py -q`
  → `16 passed in 6.31s`.
- Task 4/5 regressions:
  `python -m pytest tests\test_agent_orchestrator.py tests\test_agent_confirmations.py -q`
  → `36 passed in 12.61s`.
- Full backend:
  `python -m pytest -q`
  → `116 passed in 45.37s`.
- Compilation:
  `python -m compileall -q app tests`
  → exit code 0, no output.

No Ark call, schema migration, route, frontend change, subagent, or reviewer
was used. This round changed only `backend/app/services/image_service.py`,
`backend/tests/test_agent_images.py`, and this report.

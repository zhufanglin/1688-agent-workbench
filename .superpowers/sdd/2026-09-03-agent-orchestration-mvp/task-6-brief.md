### Task 6: Add paid image generation as a gated, resumable workflow step

**Files:**
- Create: `backend/app/services/agent_image_handler.py`
- Modify: `backend/app/services/agent_orchestrator.py`
- Modify: `backend/app/services/image_service.py`
- Modify: `backend/app/services/workflow_registry.py`
- Test: `backend/tests/test_agent_images.py`
- Test: `backend/tests/test_images.py`

**Required behavior:**
- Follow TDD. First prove an image workflow pauses with `generate_paid_assets`, produces zero image requests before approval, and exposes the confirmation.
- Exact user approval through Task 5 only returns the Task to `queued`; on controlled resume, consume the matching approved confirmation, move the waiting image step back to executable state, and perform exactly one slot call.
- `AgentImageHandler.generate_step(...)` must reject calls without an approved matching confirmation.
- Use planned asset slots and stable per-slot idempotency keys. Persist the ImageCall ID in step output.
- Generated images remain `accepted=False` and `review_status="pending"`; never auto-accept.
- A second resume must not call the image client again.
- Distinguish pre-call failures from response-received/local-persistence failures. After a response with uncertain persistence, mark step `possibly_billed`, task `needs_attention`, and never automatically retry.
- Before-call transient failure may follow the existing explicit retry policy only.
- Dedicated image path must not enter the text Skill/model execution path.
- Run focused image tests, Task 4/5 regressions as relevant, full backend suite, and compileall.

**Global constraints:**
- Preserve user ownership, confirmation version/idempotency, and all Task 4 crash/evidence invariants.
- All tests use fakes; do not call Ark or any paid API.
- No HTTP routes or frontend changes in this task.
- Do not spawn subagents or reviewers.

Append red/green evidence, files, and concerns to `task-6-report.md`.

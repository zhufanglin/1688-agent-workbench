### Task 6 fix round 2/5

Read `task-6-fix-1-brief.md`, `task-6-report.md`, reviewer result, and updated `progress.md`.

One Critical finding remains: `ImageService.generate` accesses `response.id` before the post-response exception boundary, while the handler only learns of a response after the service returns. A response object whose `id` accessor raises was classified `failed_retryable` and replayed.

Follow TDD:
- Add a red adversarial test whose provider returns an object but whose `id` accessor raises `TimeoutError`.
- The first turn must become step `possibly_billed` / task `needs_attention` after exactly one provider call.
- Explicit and automatic resume must not call the provider again.
- In `ImageService.generate`, separate provider-await failures from all work after a response object is returned. Wrap every post-response operation, including attribute access, with the existing non-retryable persistence/uncertainty exception.
- Do not regress deterministic slot claim or ownership checks.

Allowed files: `backend/app/services/image_service.py`, the minimum Task 6 test file, and report. Run focused, Task4/5 regressions, full backend, compileall. Fakes only; no Ark/subagents. Append evidence to `task-6-report.md`.

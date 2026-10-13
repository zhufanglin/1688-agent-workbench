### Task 6 fix round 1/5

Read `task-6-brief.md`, `task-6-report.md`, `task-6-review-package.md`, and updated `progress.md` fully.

**Critical 1 — paid response can become retryable:**
- Add a red test injecting failure after provider response during output validation/final SkillRun flush.
- After provider response, all downstream exceptions must become post-response persistence uncertainty: step `possibly_billed`, task `needs_attention`, and explicit/automatic resume makes zero additional provider calls.

**Critical 2 — concurrent resume double charge:**
- Add a deterministic two-session interleaving regression test.
- Persist a deterministic per-slot execution claim before the provider call. Only the claim creator can call; a concurrent/stale resume must never call again, even if it holds stale task state or observes a consumed approval.
- Preserve sequential completed-step idempotency and approved-confirmation requirements.

**Important 3 — cross-user reference file disclosure:**
- Add service/API-level red coverage where an actor owns the task but references another user's StoredFile.
- Validate task ownership and every reference-file owner before reading/encoding and before any provider call. Return the existing non-disclosing authorization/not-found behavior and keep provider calls at zero.

**Allowed files:** Task 6 files plus the minimum repository/test file required for scoped file lookup. Record any expansion.

Run focused image tests, Task 4/5 regressions, full backend suite, and compileall. Fakes only, no Ark, no subagents. Append red/green evidence to `task-6-report.md`.

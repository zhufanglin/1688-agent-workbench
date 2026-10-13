# Step 6 backend candidate review and file provenance report

Implemented the bounded Step 6 backend contract in the authorized dirty workspace. No commits, resets, credential reads, live/paid provider calls, service restarts, subagents, or frontend edits were made. Step 4 approval behavior and the Step 5 history summary contract remain unchanged.

## Changed files

- `backend/app/api/ecommerce_jobs.py`: added the owner-bound candidate review route, terminal/source validation, transactional optimistic revision handling, human review state transitions/history, and read-only legacy defaults in public full-job representations.
- `backend/app/api/files.py`: added owner-scoped ecommerce candidate/reference provenance, safe same-owner conversation linkage, generated-candidate origin classification, and the validated optional `conversation_id` filter while preserving the existing array response and old source fields.
- `backend/app/services/ecommerce_generation/contracts.py`: added strict `CandidateReviewRequest` validation for `accepted|rejected` and integer versions at least 1.
- `backend/app/services/ecommerce_generation/preparation.py`: exposed `review_available: true` in capabilities.
- `backend/app/services/ecommerce_generation/store.py`: added a read-only, owner-filtered ecommerce source iterator using 250-row keyset batches until the owner's rows are exhausted; review writes continue through the existing `BEGIN IMMEDIATE` `decide` transaction.
- `backend/tests/test_ecommerce_review.py`: added integration coverage for authentication, strict payloads, terminal gating, ownership/membership/content availability, serialized stale revisions, acceptance/supersession/rejection, automatic-result isolation, durable history, legacy defaults, no provider/executor side effects, provenance privacy, conversation filtering, deduplicated candidate files, and provenance beyond 1000 owned jobs.
- `docs/step6-backend-report.md`: this report.

## TDD red/green evidence

Commands ran from `backend`:

1. Before production implementation, `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_review.py -q` produced **7 failed, 1 warning**. The failures were the expected missing review route (404), missing review defaults/capability, missing `source_ecommerce_jobs`, and ignored conversation filtering.
2. After the minimal route/store/provenance implementation, the same command produced **7 passed, 1 warning**.
3. After strengthening pending-state and non-current-rejection coverage, `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_review.py tests/test_files.py -q` produced **12 passed, 1 warning**. Two test-only bracket typos and one incorrect hand-written expected status were corrected during this refinement; no production workaround was made.
4. Initial pre-review related suite: `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_review.py tests/test_ecommerce_history.py tests/test_ecommerce_api.py tests/test_ecommerce_approval.py tests/test_ecommerce_generation.py tests/test_image_preparation.py tests/test_files.py tests/test_agent_images.py tests/test_images.py -q` produced **86 passed, 1 warning in 38.77s**, exit 0.
5. `.venv\Scripts\python.exe -m py_compile app/api/ecommerce_jobs.py app/api/files.py app/services/ecommerce_generation/contracts.py app/services/ecommerce_generation/preparation.py app/services/ecommerce_generation/store.py tests/test_ecommerce_review.py` exited 0.
6. Ruff was not available in the project virtual environment (`No module named ruff`), so no dependency was installed and no Ruff result is claimed. The warning in pytest is the existing Pydantic warning that `Plan.copy` shadows `BaseModel.copy`.

## Contract behavior and concerns

- Candidate review requires authentication, owned job membership, one of the four terminal statuses, and an owned `READY` file whose bytes resolve. Every source check precedes the serialized review write. Missing, deleted, unavailable, cross-owner, and non-candidate files return 404; nonterminal jobs and stale revisions return 409.
- `review_revision` defaults to 1 for legacy reads and increments on every successful decision. `accepted_file_id` is independent of automatic `selected`. Accepting supersedes any previous human acceptance; rejecting clears `accepted_file_id` only for the current accepted file. Automatic `accepted`, `quality`, `selected`, and job status are not changed.
- Each successful decision appends `actor_id`, `file_id`, `decision`, UTC `at`, and resulting `revision` to `review_history` in the same SQLite job-body transaction. Stale retries do not append or execute side effects.
- File provenance is derived only from the authenticated owner's ecommerce jobs. Candidate versions are 1-based; legacy human review/revision defaults are `pending`/1. Candidate files are classified as `generated_image`; references retain their prior origin unless they are generated elsewhere. Corrupt cross-owner job/file/conversation references do not expose the other owner's data.
- Conversation filtering first validates the conversation with the existing owner-bound helper, then returns only files with a genuine existing source link to that conversation. Standalone ecommerce jobs do not invent conversation sources, and existing conversation/task/version source collections are not overwritten.
- No interface deviations are known. Ecommerce source reads use bounded 250-row owner/keyset queries until exhaustion; there is no total-job cap and no silent provenance truncation.

## Post-review fixes

- Removed the initial 1000-job total cap. Regression RED: `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_review.py::test_file_provenance_reads_all_owned_jobs_in_bounded_batches -q` failed because a previously uploaded candidate referenced by the 1001st job remained `origin_kind: uploaded`. After replacing the total cap with 250-row `rowid` keyset batches, the same test passed (**1 passed, 1 warning in 22.52s**).
- Made candidate review consistently file-based for deduplicated generated bytes. Every attempt in the job with the reviewed `file_id` now receives the decision; accepting supersedes human-accepted attempts for other files only, while rejecting updates all matching attempts and clears `accepted_file_id` only when it names that file. One request still increments revision once and appends one history event. Regression RED: the duplicate-file test showed the second matching attempt remained `pending`; after the fix, the duplicate-file and 1000-boundary tests passed together (**2 passed, 1 warning in 29.56s**).
- Fresh post-review related suite: `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_review.py tests/test_ecommerce_history.py tests/test_ecommerce_api.py tests/test_ecommerce_approval.py tests/test_ecommerce_generation.py tests/test_image_preparation.py tests/test_files.py tests/test_agent_images.py tests/test_images.py -q` produced **88 passed, 1 warning in 118.30s**, exit 0.

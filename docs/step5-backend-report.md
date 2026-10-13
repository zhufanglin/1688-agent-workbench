# Step 5 backend read-only ecommerce task history report

Implemented the bounded backend history contract in the authorized dirty workspace. No commits, resets, credential reads, live/paid provider calls, service restarts, subagents, frontend edits, or `runninghub-clone` changes were made.

## Changed files

- `backend/app/api/ecommerce_jobs.py`: added owner-scoped `GET /api/ecommerce-jobs`, validated `limit`/`cursor` inputs, and an explicit summary allow-list. The list route is registered before dynamic `/{ident}` routes. Existing creation, full-detail GET, by-request GET, approval, and rejection handlers were not changed.
- `backend/app/services/ecommerce_generation/store.py`: added stateless URL-safe base64 cursor validation and a parameterized SQLite keyset query ordered by `created_at DESC, id DESC`. Every query includes the authenticated owner predicate and fetches only `body` for that owner.
- `backend/tests/test_ecommerce_history.py`: added integration coverage for authentication, empty results, exact summary fields, privacy, legacy jobs, full-detail recovery, owner isolation, copied/missing cursors, deterministic keyset pagination, default/bounded limits, malformed cursors, and the no-side-effect guarantee.
- `docs/step5-backend-report.md`: this report.

## Contract delivered

- `GET /api/ecommerce-jobs` defaults to `limit=20`; FastAPI rejects limits outside `1..50` with 422.
- Response shape is `{items: [...], next_cursor: null|string}`. Each item contains only `id`, `request_id`, `brief`, `status`, `image_type`, `size`, `conversation_id`, `created_at`, `updated_at`, and `candidate_count`.
- Briefs are bounded to 200 characters. Candidate count comes from the saved attempts list. Legacy jobs without `size` use `1440x3120` for detail images and `1024x1024` for main/SKU images. Jobs without an `updated_at` use their saved `created_at`, keeping the field non-null without consulting external state.
- Cursor payloads are `[created_at,id]`. Input is bounded to 512 URL-safe base64 characters and must decode to an aware ISO timestamp plus canonical UUID. Malformed cursors return 400; missing-row or another owner's well-formed cursor is treated only as an ordering boundary and never causes an ownership-sensitive lookup/error.
- Pagination uses SQL parameters and the stable keyset predicate `(created_at < cursor.created_at) OR (created_at = cursor.created_at AND id < cursor.id)` under `owner = ?`.
- Listing is read-only: it does not instantiate `Providers`, submit executor work, approve/reject/resume jobs, or update status/body data.
- Existing owner-bound full GET remains available, including attempts for legacy owned jobs; cross-owner full GET remains 404. Existing creation and approval-gate behavior is unchanged.

## TDD and verification evidence

Commands ran from `backend`:

1. `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_history.py -q` before implementation: **15 failed, 1 warning**. All behavioral cases reached the missing root GET and failed with the expected 405 (one pagination case then lacked `next_cursor`).
2. The same command after the minimal route/store implementation: **15 passed, 1 warning**.
3. After adding explicit default-page-size and owned full-attempt coverage: **16 passed, 1 warning**.
4. `.venv\Scripts\python.exe -m pytest tests/test_ecommerce_history.py tests/test_ecommerce_api.py tests/test_ecommerce_approval.py tests/test_ecommerce_generation.py tests/test_image_preparation.py -q`: **56 passed, 1 warning**, exit 0.
5. `.venv\Scripts\python.exe -m pytest tests -q`: **394 passed, 5 failed, 1 warning**. The five failures are outside Step 5 paths in `test_agent_end_to_end.py` (two parametrizations), `test_message_sources.py`, `test_skill_entries.py`, and `test_task_field_contracts.py`; their responses lack expected Agent task/assistant/confirmation fields. Step 5 did not change those paths, so they were preserved for the owning workstream rather than modified.
6. Fresh final scoped command from item 4: **56 passed, 1 warning in 24.42s**, exit 0.

The warning in all scoped runs is the existing Pydantic warning that `Plan.copy` shadows `BaseModel.copy`.

## Deviations and concerns

- No Step 5 interface deviations.
- The repository-wide backend suite is not fully green because of the five unrelated Agent-flow failures listed above. The ecommerce history and adjacent approval/creation/engine/preparation suites are green together.
- The cursor is opaque-by-contract rather than encrypted or signed, consistent with the brief's allowed base64 JSON design. It contains only the saved ordering tuple and does not grant access; owner filtering is applied independently on every query.

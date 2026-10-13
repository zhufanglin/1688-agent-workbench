### Task 1: Enforce user ownership at every task, confirmation, and image boundary

**Files:**
- Modify: `backend/app/api/tasks.py`
- Modify: `backend/app/api/confirmations.py`
- Modify: `backend/app/api/images.py`
- Modify: `backend/app/repositories/tasks.py`
- Modify: `backend/app/repositories/confirmations.py`
- Test: `backend/tests/test_security_and_recovery.py`
- Test: `backend/tests/test_confirmations.py`
- Test: `backend/tests/test_images.py`

**Interfaces:**
- Consumes: `request.state.user_id`, `Task.user_id`, `ConfirmationRequest.task_id`, `ImageCall.task_id`.
- Produces: `TaskRepository.get_for_user(task_id: str, user_id: str) -> Task | None`; `ConfirmationRepository.get_for_user(confirmation_id: str, user_id: str, *, for_update: bool = False) -> ConfirmationRequest | None`; image ownership helper `get_image_for_user(session, image_call_id: str, user_id: str) -> ImageCall | None`.

**Required behavior:**
- Write failing API ownership tests first.
- Foreign task detail/retry, confirmation approve/reject/information, and image accept/reject return 404.
- Task, confirmation, and image list endpoints include only current-user records.
- Repository lookups join through Task ownership where needed.
- ConfirmationGate must receive or enforce the current user so internal resolution cannot bypass ownership.
- Preserve all existing same-user behavior and error envelopes.
- Run `.\.venv\Scripts\python.exe -m pytest tests\test_security_and_recovery.py tests\test_confirmations.py tests\test_images.py -q` from `backend`.

**Global constraints:**
- Unauthorized objects return 404 without revealing existence.
- Do not make Ark calls; tests use fakes.
- Do not modify unrelated UI or model configuration.
- Do not spawn subagents or reviewers.


# Task 1 report — user ownership isolation

## Status

DONE

## Modified files

- `backend/app/api/tasks.py`
- `backend/app/api/confirmations.py`
- `backend/app/api/images.py`
- `backend/app/repositories/tasks.py`
- `backend/app/repositories/confirmations.py`
- `backend/app/services/confirmation_gate.py` — required so internal confirmation resolution uses the current actor/user when performing its ownership-scoped lookup.
- `backend/tests/test_security_and_recovery.py`
- `backend/tests/test_confirmations.py`
- `backend/tests/test_images.py`

## Implementation summary

- Tasks use `TaskRepository.get_for_user` for detail and retry, and task lists filter by `request.state.user_id`.
- Confirmations join through `Task.user_id` for list/detail access. `ConfirmationGate` passes the current actor through to `ConfirmationRepository.get_for_user(..., for_update=True)` for approve, reject, and missing-information updates.
- Image list, accept, and reject paths join through the owning task. Image generation verifies task ownership before it can obtain or call the image client.
- Foreign objects therefore resolve to 404 (or an empty user-scoped list), without exposing the foreign record.

## Red test evidence

After adding the ownership API tests and before implementation, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_security_and_recovery.py tests\test_confirmations.py tests\test_images.py -q
```

Result: `3 failed, 15 passed in 8.03s` (exit code 1).

- Task list returned both the current user's and a foreign task.
- Confirmation list returned both the current user's and a foreign confirmation.
- Foreign image accept returned `200` instead of `404`.

These were the intended pre-implementation failures; no Ark client was used.

## Green test evidence

Fresh required verification, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_security_and_recovery.py tests\test_confirmations.py tests\test_images.py -q
```

Complete result summary: exit code 0; `18 passed in 7.74s`.

Additional syntax verification:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app
```

Complete result summary: exit code 0; no compiler output.

## Self-review and remaining concerns

- Confirmed every task, confirmation, and image API lookup added in this task includes the current user directly or joins through `Task.user_id`.
- Confirmed the confirmation service, not only the route, executes its resolution lookup with the actor/current user, preventing its resolution path from bypassing ownership.
- Confirmed the foreign-image generation guard runs before `image_service(...)`, so it cannot invoke an image client for a foreign task.
- Existing same-user coverage remains green in the required test set.
- No Git repository was initialized and no commit was created.
- Remaining concern: the task brief's file list did not name `backend/app/services/confirmation_gate.py`, but its explicit requirement that `ConfirmationGate` enforce the current user requires this narrowly scoped service change.

## Review repair round 1

### Status

DONE

### Modified files in this round

- `backend/app/services/confirmation_gate.py`
- `backend/app/api/tasks.py`
- `backend/app/api/confirmations.py`
- `backend/app/api/images.py`
- `backend/app/api/files.py`
- `backend/app/api/conversations.py`
- `backend/tests/test_confirmations.py`
- `backend/tests/test_images.py`
- `backend/tests/test_files.py`
- `backend/tests/test_pilot_workflow.py`

### Root cause and repair

- `ConfirmationGate.reject` checked a blank reason before it executed its ownership-scoped lookup. It now resolves the pending confirmation first, so a foreign record is always hidden with `404`; same-user blank reasons are still rejected afterwards.
- `ConfirmationGate.request` selected a task by ID without a user condition. It now requires `user_id` and uses `TaskRepository.get_for_user`; all call sites pass the current task owner.
- Task, confirmation, image, file, and conversation APIs no longer default a missing request identity to `pilot`; they read the authentication middleware's `request.state.user_id` directly, failing closed if middleware has not established identity.
- File detail, content download, and deletion now use a user-scoped `get_file_or_404`, as list/upload already did.
- Image-generation coverage verifies the existing task-ownership guard returns `404` before the fake image client receives a request.

### Red test evidence

After adding the review coverage and before the repair, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_security_and_recovery.py tests\test_confirmations.py tests\test_images.py tests\test_files.py -q
```

Result: exit code 1; `3 failed, 20 passed in 10.23s`.

- A blank-reason reject against a foreign confirmation returned `422`, demonstrating the validation-order leak.
- A scoped confirmation-creation call raised `TypeError` because `request` did not accept `user_id`.
- A foreign file metadata request returned `200`.

The new foreign-image-generation test was already green before this repair: the previous round's guard correctly returned `404` before `FakeImages.generate` was called.

### Green verification evidence

Fresh required test command, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_security_and_recovery.py tests\test_confirmations.py tests\test_images.py tests\test_files.py -q
```

Complete result summary: exit code 0; `23 passed in 9.85s`.

Final fresh rerun after the report update: exit code 0; `23 passed in 9.26s`.

```powershell
.\.venv\Scripts\python.exe -m compileall -q app
```

Complete result summary: exit code 0; no compiler output.

### Self-review and remaining concerns

- Confirmed no `getattr(request.state, "user_id", "pilot")` fallback remains under `backend/app`.
- Confirmed all file detail/content/delete paths carry the current user into the lookup, and foreign file requests return the established `file_not_found` envelope.
- Confirmed `reject` executes its user-scoped confirmation lookup before blank-reason validation.
- No Ark call was made; image tests use `FakeImages`.
- No Git repository was initialized and no commit was created.
- Remaining concern: `request.state.user_id` is guaranteed for API requests by the existing middleware. Directly invoking route functions outside the application middleware now fails closed via a missing state attribute rather than silently acting as `pilot`.

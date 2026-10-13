# Step 4 backend approval boundary report

Implemented in the authorized dirty workspace without commits, resets, credential reads, live provider calls, service restarts or frontend changes. Used test-driven-development (including writing-good-tests reference) and verification-before-completion.

## Changed files

- `backend/app/api/ecommerce_jobs.py`: HTTP creation is pending only; full in-memory PIL verify/decode; owner-bound conversation/reference validation; frozen approval summary; version/expiry/config/source validation; approve/reject endpoints; read-only by-request lookup; private settings snapshot passed into execution.
- `backend/app/services/ecommerce_generation/contracts.py`: validated size, optional configuration revision/conversation, strict decision version payload.
- `backend/app/services/ecommerce_generation/store.py`: pending creation metadata, owner-bound request lookup, SQLite BEGIN IMMEDIATE decision transaction. Internal create defaults to queued only for existing internal engine callers/fixtures; HTTP always passes approval metadata and never submits from creation.
- `backend/app/services/ecommerce_generation/preparation.py`: approval availability and non-secret execution revision shared by prepare/capabilities. Endpoint values contribute only to a hash. Revision includes image/vision model, endpoints, enabled state and versioned execution options.
- `backend/app/services/ecommerce_generation/engine.py`: consumes validated request size.
- `backend/tests/test_ecommerce_api.py`: intentionally changed old immediate-dispatch expectation to require approval.
- `backend/tests/test_ecommerce_approval.py`: new gate integration coverage with provider fakes and real API/store/executor.
- `backend/tests/test_ecommerce_generation.py`: all three accepted image purposes/sizes exercised at provider image boundary.

## Verification and red evidence

Commands run from `backend` unless stated otherwise:

1. `.venv/Scripts/python.exe -m pytest tests/test_ecommerce_approval.py tests/test_ecommerce_api.py -q`: initial 12 failed, 1 passed. Expected missing size support and old `queued` versus required `waiting_confirmation`. After size-schema implementation, rerun produced 13 failures including old automatic creation behavior, absent approval routes, absent approval availability and truncated-pixel acceptance.
2. Initial gate implementation targeted run: 32 passed.
3. Frontend-requested expiry/revision refinements: `.venv/Scripts/python.exe -m pytest tests/test_ecommerce_approval.py -q` produced 2 failed, 10 passed: GET still pending after expired approval; creation revision returned 409 instead of agreed 422. Implemented durable expired state and creation 422.
4. Provider planning count correction: `.venv/Scripts/python.exe -m pytest tests/test_ecommerce_approval.py::test_zero_iteration_summary_and_non_secret_revision -q` failed with `1 == 2` before correcting planning to include both initial planning and copy-check calls.
5. Final: `.venv/Scripts/python.exe -m pytest tests/test_ecommerce_approval.py tests/test_ecommerce_api.py tests/test_ecommerce_generation.py tests/test_image_preparation.py -q` — **40 passed, 1 existing warning, 23.00s**, exit 0. Warning is existing Plan.copy field shadowing BaseModel.copy.
6. Workspace-root scoped `git diff --check -- backend/app/api/ecommerce_jobs.py backend/app/services/ecommerce_generation backend/tests/test_ecommerce_api.py backend/tests/test_ecommerce_approval.py backend/tests/test_ecommerce_generation.py` — exit 0 (these existing workspace files are largely untracked, so pytest is the meaningful verification).

Coverage includes pending creation/reads with zero provider construction; concurrent duplicate approvals with single execution; wrong version, expired, reject, owner boundary, missing keys/disabled engine, config/endpoint drift, changed reference bytes, truncated pixels, size mismatch, request-key conflicts, settings/source changes while execution is queued, restart recovery without replay, rejected duplicate requests, shutdown dispatch failure without retry, zero-iteration call bounds and prepare/capabilities revision alignment.

## Contract details and limitations

- Agreed with frontend owner: creation configuration revision mismatch is **422**, distinguishing a pre-creation validation issue from a request-key conflict. Approval configuration mismatch remains **409**.
- An expired decision atomically records `status: expired`, then responds **410**; duplicate expired decisions also return 410. GET remains read-only and does not itself persist expiry.
- Approval has `planning_calls: 2` (initial plan plus copy-check), `max_review_calls: 1 + max_iterations`, `max_image_calls: 1 + max_iterations`, manual acceptance required, and unknown actual cost. Default legacy max_iterations remains 2; explicit 0 is supported.
- Approved source is written exclusively and fsynced within the serialized decision before the queued transition commits. Execution uses that source and a deep copy of Settings; credentials are never persisted in the job or returned publicly. Existing source uploads can change later without changing approved bytes.
- A snapshot write error returns 409 and leaves the job pending for rejection/new-task flow. An existing partial snapshot is never overwritten. A submit failure marks `failed_or_uncertain`; repeats never resubmit. A crash between committing queued and dispatch is intentionally not replayed; startup marks queued work interrupted.
- Existing internal engine queued fixtures and old Agent confirmation engine remain unchanged. No model approval tool was added.
- This verification covers the bounded backend feature and adjacent preparation/engine behavior, not the entire dirty-workspace backend suite or paid provider fidelity.

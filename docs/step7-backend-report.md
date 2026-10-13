# Step7 backend report

Date: 2026-09-13 (Asia/Shanghai)

## Outcome

Implemented the bounded local listing HTTP bridge under `/api/listing-offline` without model, network, browser, publishing, credential, budget, or legacy chat-model changes.

The bridge now provides:

- Owner-scoped controlled material bundle creation from existing `READY` uploaded image file IDs only.
- Opaque bundle-relative media paths, source and copy SHA-256 checks, Pillow format/integrity checks, per-file upload-size bounds, a 40-file request cap, and set-idempotent bundle creation.
- Read-only product and bundle validation through the existing `listing_offline.core.validate_product` implementation, with nested bad types returned as business issues and filesystem paths suppressed.
- Owner/bundle/snapshot-isolated immutable tasks with deterministic plan/preview generation, `BLOCKED` or `OFFLINE_READY` terminal status, and idempotent concurrent creation.
- Owner-gated list/detail/revalidate/preview endpoints. Preview always revalidates both the original uploaded files and controlled bundle copies; deletion, missing bytes, tamper, or checksum drift updates latest validation and returns `409 preview_unavailable` while preserving the historical terminal task status.
- Escaped HTML served with `default-src 'none'`, no script/base/connect/object/image access, CSP sandboxing, `nosniff`, and `no-store`.
- A separate durable SQLite ledger at `settings.storage_dir/listing-offline/http-ledger.sqlite3`, using `BEGIN IMMEDIATE`, owner-scoped uniqueness constraints, and restart persistence. Controlled copies stay under `settings.storage_dir/listing-offline/bundles`.

## TDD evidence

Red, before route or bridge implementation:

```text
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_listing_offline_http.py -q
8 failed, 1 warning in 8.72s (exit 1)
```

The failures were the expected missing-contract failures: authenticated requests reached missing routes and returned 404, while anonymous access was already intercepted as 401 by the existing session middleware.

First green after the minimal route/store implementation:

```text
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_listing_offline_http.py -q
8 passed, 1 warning in 8.19s (exit 0)
```

Focused contract coverage was then expanded for adversarial nested product types, restart durability, order-independent bundle reuse, owner-scoped bundle use, and concurrent idempotency:

```text
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_listing_offline_http.py -q
19 passed, 1 warning in 14.11s (exit 0)
```

Relevant compatibility verification:

```text
cd backend
.\.venv\Scripts\python.exe -m pytest tests\test_listing_offline_unit.py tests\test_listing_offline_http.py tests\test_files.py tests\test_security_and_recovery.py -q
44 passed, 1 warning in 22.30s (exit 0)
```

Syntax compilation:

```text
cd backend
.\.venv\Scripts\python.exe -m compileall -q app\api\listing_offline.py app\services\listing_offline\http_bridge.py tests\test_listing_offline_http.py
compileall: PASS (exit 0)
```

The sole warning in pytest is the existing Pydantic warning from `app/services/ecommerce_generation/contracts.py` that field `Plan.copy` shadows a parent attribute. Step7 does not change that file or behavior.

## Changed files

- `backend/app/api/listing_offline.py` — strict request schemas and HTTP routes.
- `backend/app/services/listing_offline/http_bridge.py` — controlled bundle storage, durable owner/task ledger, validation, idempotency, preview security projection.
- `backend/app/main.py` — bridge initialization and router registration only.
- `backend/tests/test_listing_offline_http.py` — HTTP/security/persistence/concurrency contract tests.
- `docs/step7-backend-report.md` — this report.

## Residual risks and intentionally excluded scope

- Controlled bundle copies are retained and no garbage-collection/delete API is included in Step7; storage use grows until a separately authorized retention policy is implemented.
- If a controlled copy itself is damaged, validation fails closed. Re-posting the same current owner/file set reuses the original bundle rather than silently repairing or versioning it; the user must create a revised file set for a new bundle/task scope.
- The ledger uses additive `CREATE TABLE IF NOT EXISTS` initialization rather than the application ORM migration path because it is deliberately isolated from the global core task hash and authorization tables.
- Revalidation never changes a historical terminal `BLOCKED`/`OFFLINE_READY` status. A formerly blocked task can become latest-validation `VALID` but still has no generated preview; a revised bundle/snapshot is required for a new ready task.
- No model suggestions, store connection, browser execution, publishing, paid calls, credentials, or arbitrary server path inputs are present.

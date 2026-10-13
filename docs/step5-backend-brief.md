# Step 5 read-only ecommerce task history

Work only in existing backend and backend docs. User authorizes current dirty workspace; no commits/resets/secrets reads/paid calls/restarts. No subagents. Follow TDD: first failing integration tests, implementation, self-review. Main owns frontend independently.

Add owner-scoped GET `/api/ecommerce-jobs` for recovering tasks across tabs/storage loss. Existing creation/approval semantics must remain unchanged; opening/listing/polling cannot instantiate Providers, submit executor jobs, approve, resume or update statuses. Add route before `/{ident}` (GET vs POST root valid).

Contract: query limit default20, range1..50; optional opaque cursor. Return `{items:[{id,request_id,brief,status,image_type,size,conversation_id,created_at,updated_at,candidate_count}],next_cursor:null|string}`. brief bounded200chars. Fields from saved job only (conversation_id nullable, size legacy default main/sku1024x1024 detail1440x3120 if missing). Sort created_at descending then id descending with stable keyset cursor (bounded validated input; SQL parameters). Only read owner rows. No secret fields, raw body, source paths, review/prompt details or other owners in summaries. Full detail stays existing GET /{id}, all existing approval routes/read-only recovery remain.

SQLite JobStore can add list_for_owner(owner,limit,cursor). Cursor base64 JSON [created_at,id] fine, strict length/type/value checks; invalidcursor400/422, limits FastAPI422. Ensure no failed/missingcursor leaks ownership. Tests: anonymous401, crossuser isolation (including guessedcursor), stable pagination same timestamps and >page rows, malformedcursor/limit, empty correct envelope, no mutations/providerconstruction, listing oldjobs withoutapproval,size; fullGET attempts remain accessible owned. Use tmp DB/fakeprovider only. Existing tests/test_ecommerce_approval.py and test_ecommerce_api.py relevant. Don't modify engine unless unavoidable.

Write docs/step5-backend-report.md with files, red/green evidence, final command counts, contracts/concerns; return short status. Send interface deviations early.

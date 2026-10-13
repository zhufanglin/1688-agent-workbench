# Autonomous ecommerce image pipeline

User approved implementation of product analysis, typed prompts, category/style routing and automatic QA/iteration on 2026-09-12. This is a backend subsystem; existing UI/Seedream endpoints remain compatible.

## Design
- Reuse authenticated `/api/files` uploads/downloads and FileStore; add `/api/ecommerce-jobs` backed by a durable SQLite job ledger under storage.
- Explicit server configuration for the proven Hanhe image model; a separate configured vision endpoint performs product analysis, typed JSON planning, text localization and product/layout review. No dependency on Codex or previous test outputs.
- Request specifies original file ID, brief, main/detail/sku, style, confirmed product facts, optional confirmed SKU, and maximum correction count. Never infer unseen SKU data from a photograph.
- Freeze copy before generation; only original and this job's current best candidate are allowed image references. Images and text are rendered entirely by the image model.
- OCR uses boxes located by vision automatically; visual reviewer also transcribes/checks text and reports product/layout concerns. Missing/invalid review cannot pass. Candidate acceptance requires no previous text regressions, improved issues, and no visual regression. Model confidence is not proof of real product fidelity.
- Save immutable call receipts before paid operations. No network retries or automatic replay after ambiguous failure. Idempotency keys are scoped to owner and fingerprint. Restart marks unfinished jobs interrupted; never bills again automatically.

## Implementation and verification
1. Tests first: typed requests, SKU facts, QA regression, invalid/missing regions, per-user idempotency and interrupted jobs.
2. Implement services/ecommerce_generation contracts, provider, store, engine; reuse isolated runner's proven image adapter/receipt semantics and regional OCR matcher.
3. Add API router and lifecycle setup to main.py, isolated settings to config.py; existing file ownership validation and result persistence.
4. Test mocked end-to-end main/detail/sku, paid failures, key redaction, duplicate concurrent claims, unauthenticated and cross-user access.
5. Configure server-side credentials from existing authorized configs without printing secrets; run the mooncake original asset via HTTP request through all automatic stages. Save actual statuses, timings, calls and limitations.
6. Document configuration, startup, request/poll/download usage and exact measured results. No production UI integration claim.

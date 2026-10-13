# Step8 final scoped re-review

Verdict: **the consolidated fix wave closes all five findings from the integrated review; no remaining critical, important, or minor finding identified in this scoped re-review.** Spec and code-quality review pass for the changes inspected. Final full-backend regression completion remains a separate readiness gate; its result was still pending when this report was written.

## Scope and method

Read the scoped re-review brief and the original integrated review. Compared the final code/tests against the workspace-relative pre-fix snapshots at `C:/Users/30290/AppData/Local/Temp/step8-final-fix-6b49b347dec544e99e1f22749ce8d607`, rather than attributing the broader dirty HEAD to this wave. Read current hosting/detail routing, chat state and DOM integration, actual runtime, real asset/offline renderers and their event handlers, and new regression cases. The final-fix report was not yet available; the coordinator supplied execution evidence below. The existing routing report records the pre-fix 448-test baseline and does not supersede the final regression gate.

No source/test changes, duplicate full-suite runs, services, live data, keys, model/provider calls, approvals, or commits were performed. This report is the only file written by this re-review.

## Issue closure

| Original issue | Closure and evidence |
|---|---|
| P1: busy A→B navigation shows/sends A under B URL | Closed. `runninghub-clone/src/realChatState.js:53` records an explicit deferred destination, clears visible A content, and leaves the original mutation targeting A. A later destination replaces the earlier one. `:72` unlocks and starts the requested authorized read after mutation completion. A response/refresh cannot repaint A while a destination is pending; uncertain A remains in persistent pending IDs. Auth invalidation clears the deferred request; deletion has equivalent completion/auth handling. State regressions cover A→B→C success, network uncertainty, 403 rejection, deletion, logout during send/delete, inaccessible destination, preserved A send protection, and the next send targeting C. The DOM remount test verifies URL B, no A content, blocked composer while pending, repeated B remount, and the next visible send targeting B. No mutation cancellation or automatic retry was introduced. |
| P2: runtime swallows download/original links, including offline preview extension | Closed. `runninghub-clone/public/runtime.js:28`–`:34` allows native behavior only for same-origin `/api/files/<validated-id>/content` with no query or `?inline=true`, and `/api/listing-offline/tasks/<validated-id>/preview` without query. Captured `data-source-href` links still use the reference runtime. The rest of the existing event handler is unchanged. `tests/runtime-file-links.test.mjs` loads the actual runtime and actual chat/library renderers, then checks uncancelled image, original and download clicks, no clone preview overlay, and continued interception of outside origins/unrelated API paths/invalid queries/reference anchors. Its second case exercises both saved-task detail and the completed offline form through actual `mountBusinessCenter`/`openOfflineListing` before clicking the resulting preview anchors. Coordinator browser verification also observed a real original-image click open an independent API-content tab. |
| P2: fallback index skips resolved containment/hidden checks | Closed in code and executable branch coverage. `backend/app/frontend_hosting.py:55` resolves the fallback index and `:56` applies the same containment and resolved-hidden checks before serving it. Existing missing-index 503 and valid-index/no-store behavior remain intact. Parameterized tests exercise root, legacy root, extensionless paths and direct indexes against external and hidden targets. Twelve simulated resolved-target cases run and pass; twelve native-file-symlink cases explicitly skip on this Windows account. Physical-symlink limitation is recorded below. |
| P2: unsupported-suite guard steals casual conversation | Closed for the introduced regression. `backend/app/services/detail_chat.py:47` now requires explicit template intent, a matched creation request, or an applicable pending template request before the early suite rejection. The exact reported casual/past-tense sentence now has a regression asserting `None` for normal Agent handling. A pending-template “白底，三张” case still rejects the unsupported multi-preview request. Existing positive A+ suite, explicit single-image/SKU, source-selection and price-field checks remain asserted; approval/source authorization code was not weakened. |
| P3: stale new-chat notice on loading saved history | Closed. `runninghub-clone/src/realChatState.js:40` clears the specific obsolete new-chat notice during saved-context load, while preserving the existing successful-response notice. The new state test verifies both behaviors. |

## Quality and interaction assessment

The changes remain confined to the identified boundaries. Deferred navigation is coordinated in the shared chat session rather than adding a second task executor; its epoch/auth checks continue protecting asynchronous reads and private records. The new tests verify visible identity and subsequent mutation destination, rather than merely testing a destination variable. Runtime exceptions match actual application-generated routes and preserve reference-navigation interception. No styles, captured page layouts, black/green visual assets, approval forms, or legacy build files were edited in this wave.

The hosting patch validates the actual fallback target. The routing patch retains unsupported-suite semantics while restoring the original no-request handoff. The new assertions strengthen coverage without weakening the preexisting field/source/approval contracts.

## Recorded verification and remaining readiness limits

Coordinator-supplied final evidence:

- Final frontend: **215 passed, 0 failed**, 53.279 seconds.
- Final production build: **exit 0**, 86 modules, 28.32 seconds; includes both file and offline-preview runtime exceptions.
- Focused chat state: **27 passed**; runtime: **2 passed**; DOM: **6 passed**.
- Focused backend routing: **37 passed**; hosting: **30 passed, 12 skipped**. The hosting total includes **12 executed simulated-resolution cases**; skips are not counted as passes.
- Previous baseline full backend: **448 passed**. Final full backend was last reported at 91% with no failure reported, but **not yet complete**; this is not a final pass claim.
- Browser original-image click now opens `/api/files/fixture-one/content?inline=true` in an independent tab, rather than the clone preview. A download click does not open the clone overlay. Native save completion is not exposed by the browser-control tool; actual runtime/default-event tests plus the earlier real-HTTP file-byte check cover the available evidence, without claiming an observed completed native save.
- Preserved old dist SHA-256, reported unchanged: `AD87E504E5E2F21B13839BA4AF532732AB310710D46542A5987CDF185082B971`.

Windows file-symlink creation fails with winerror 1314 for this account. The executed simulated-resolution cases prove the containment branches, but do not substitute for a physical filesystem-link integration test. This environment limitation is explicit and is not an unresolved code finding; physical cases should run on a suitable host when available.

Once the final backend suite completes successfully, this scoped review presents no remaining code-review blocker to the **local trial** selection described by the existing launcher/rollback plan. The coordinator owns that final gate and launch. This verdict does not claim paid-provider quality/cost acceptance, production cloud/TLS/multiuser readiness, or authorization to approve a real job, publish, merge, or push.

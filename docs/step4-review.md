# Step 4 independent approval bridge review

Verdict: **approved for the bounded Step 4 scope** after scoped re-review of the frontend fixes. Findings 1–2 and the missing-job recovery lock below are addressed. No blocking backend approval-boundary defect was found in the reviewed source snapshot.

## Scope and evidence

Read the backend brief, Step 4 frontend progress, review package, backend implementation report, and current scoped API, store, contracts, preparation, engine/provider, frontend state/dialog/client and relevant tests. The workspace contains untracked and pre-existing dirty files; this is a source-snapshot review, not a clean commit diff review.

This reviewer did not rerun the reported frontend 148 tests/build or backend 40 provider-fake tests. Those results are implementation-owner evidence, not independent execution evidence. No live provider calls, credentials reads, restarts, product-source edits or subagents were used. Browser QA proceeds separately with the frontend owner.

## Findings addressed on re-review

1. **P2 — Preserve the recovery pointer on an ambiguous creation HTTP 503.** `runninghub-clone/src/imagePreparationState.js`, `requestApproval` catch branch (reviewed line 105), classifies every 503 as a definitive no-job result and clears the saved request key. A proxy can return 503 after the upstream creation has committed; clearing the only pointer strands that pending job and permits a second application. Preserve the pointer and require read-only recovery for generic 503, or use a verified application error code that proves creation did not occur. This does not itself bypass paid approval, but violates uncertain-creation recovery. Add a regression covering the retained pointer, blocked second POST and successful lookup.

2. **P2 — Invalidate checked parameters after definitive creation validation failure.** The same catch branch clears the request key on 400/422 but leaves `state.result.valid` and its old configuration revision intact. In particular, backend configuration drift returns 422; the still-enabled application button keeps resending a revision already rejected by the backend. Clear the checked result for these errors and require a new prepare check. Verify no second creation can occur until rechecking and that the new revision is sent afterward.

Fresh source inspection confirms 503 now preserves the recovery pointer and uncertainty state; deterministic rejection clears the checked result, and failure to clear browser storage retains the pointer. Regression tests cover 503 recovery through a new flow and 422 blocking another creation until preparation is performed again. The owner reports initial regression failures followed by 23 targeted passes and then 14 flow/DOM passes including the added abandonment DOM test. This reviewer inspected those tests and fixes without repeating the suites; final whole-suite/build verification remains the owner's responsibility.

## Reviewed invariants

- HTTP creation always supplies approval metadata and persists `waiting_confirmation`; it does not construct Providers or submit execution. The only ecommerce executor submission is the explicit approve route. Internal queued store fixtures do not expose a second HTTP execution path, and no model approval tool was found.
- Owner-bound SQLite `BEGIN IMMEDIATE` serializes decision validation and mutation. Only the first committed queued transition dispatches. Approval repeats return current state; reject/running conflicts, version checks and durable expiry fail closed. Submission failure and restart recovery do not replay work.
- Approval validates decoded owned reference bytes and execution configuration, writes an exclusive fsynced source snapshot, and passes a deep Settings copy into execution. Later upload replacement and live Settings mutation do not alter approved execution inputs.
- Size is validated by purpose and consumed by the engine. The approval bounds match two planning/copy-check calls, at most `1 + max_iterations` image calls, and one review per candidate. Credentials/endpoints are not exposed in the approval summary.
- Frontend creation and approval are separate explicit operations. Auth epochs and identity checks drop stale private responses, decision uncertainty requires GET recovery, and paid candidate files are linked from real backend attempts. Broader polling and gallery/library work remain outside this review.

## Missing-job recovery addressed; remaining scope

The original uncertain-creation/lookup-404 lock now has an explicit two-click local abandonment action. Fresh inspection confirms it requires a missing lookup and no known job, is disabled during requests, preserves the last abandoned request identifier before clearing the active pointer, and performs no server mutation or approval. The interface states that it does not cancel a server application; any later-created pending job still requires explicit approval. Flow and DOM regressions cover the deliberate confirmation and return to preparation. This resolves the reported lock within Step 4.

The approval summary now displays backend planning and review call bounds and non-default style, with escaping retained. No additional blocking issue was found in this scoped re-review. The current pointer and last abandoned identifier use sessionStorage, so recovery remains limited to the surviving tab session; full history/library recovery is future scope.

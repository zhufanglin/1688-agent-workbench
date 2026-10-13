# Step8 final scoped re-review

Re-review the single final fix wave against the five findings in `docs/step8-review-report.md`. Read the final-fix report when available and inspect current code against the pre-fix snapshots at:

`C:/Users/30290/AppData/Local/Temp/step8-final-fix-6b49b347dec544e99e1f22749ce8d607`

Snapshot subdirectories preserve workspace-relative paths. Backend HEAD remains 89552c96efd1b02893426c75383b9366e6d603e9; no commits and broader dirty HEAD is NOT this change set. Frontend is not a git checkout. Existing integrated review remains the baseline; only this consolidated fix wave and its effects require re-review.

Scope: chat deferred busy navigation and stale notice; actual runtime interception of file/download/original/controlled offline preview links; fallback index resolved-path protection; casual past-tense multi-image intent routing. Relevant files and focused tests are listed in final-fix report. Verify user-specified black/green interactions and reference navigation remain intact, mutations are neither cancelled nor retried, and authorization/uncertain-send boundaries survive deferred navigation. Verify both route identity and next send target, including A→B→C/remount/logout/failure/delete. Do not treat a full green suite as stronger than a reproduced issue.

Finding2 also affects actual offline preview anchors at `src/businessCenter.js` and `src/offlineListing.js` under `/api/listing-offline/tasks/<id>/preview`; coordinator identified the same blanket runtime interception while the fix wave was still open. Validate the narrow exception and actual renderer/runtime regression, not only direct HTTP fetch.

Environment limitation: true file symlinks cannot be created by this Windows account (winerror1314); expected physical symlink fixtures skip explicitly. Resolved-target branch tests must still execute and prove outside/hidden protection; record residual OS-level test limitation, do not describe skipped cases as passes.

Pre-fix full backend:448 passed. Full final suites may still be running during review; keep their result as an explicit separate gate, do not rerun a second expensive full suite. You may use bounded isolated in-memory diagnostic checks. No code/test changes, no service restart, no real data/model calls, no paid approvals, no keys or commits.

Write `docs/step8-scoped-rereview-report.md` with verdict, issue closure evidence, any remaining critical/important/minor findings and readiness limits. This is one scoped re-review, not an open-ended reimplementation. Coordinator will adjudicate and perform final local launch only after all gates pass. Return findings with precise paths/lines.

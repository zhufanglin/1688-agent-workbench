# Step8 integrated independent review

Verdict at review: **changes required before selecting the new default local trial shell**. Spec compliance is partial; code quality needs four bounded fixes below. The reported green focused gates do not cover these scenarios. Full-backend-suite evidence was still pending when this report was written; it must remain a separate readiness gate.

## Scope and evidence

Read `step8-review-brief.md`, both snapshot-based review packages (the supplement supersedes earlier App/pageRoutes diffs), the backend hosting report, frontend progress and local-entry documents, and current relevant source/tests. Reviewed the actual hosting/launcher, route normalization, shared chat state and iframe lifecycle, runtime anchor handling, asset rendering, and Agent/detail-chat dispatch boundaries together. Did not attribute the entire dirty HEAD diff to Step8.

Coordinator-reported gates: frontend 204 tests and build passed; real HTTP acceptance passed; hosting/launcher/HTTP focused 20 passed; routing focused 26 passed. Hosting report additionally records 34 hosting/health/security tests. The routing report was not yet present and the full backend suite was not yet final. These are recorded evidence, not suites rerun by this reviewer.

Performed only three new, isolated in-memory diagnostic checks: the actual JS chat session with deferred fake API; actual `public/runtime.js` in jsdom with stubbed fragment fetch; and actual `detail_chat.route` with empty fake history. No services, databases, user data, model keys, provider calls, approvals, source/test edits, or commits. The only file authored is this report.

## Findings requiring fixes

### 1. [P1] A busy request can leave URL B displaying and sending into conversation A

Location: `runninghub-clone/src/realChatState.js:51` (`start` returns immediately when locked), integrated with `src/App.jsx:44` and `src/realChat.js:145`.

Scenario: open conversation A, send a message, then use browser history or edit the hash to `#generator?conversation=B` while that request is pending. App remounts the iframe for B and the new view subscribes to the shared A state. `start({conversationId:'B'})` returns false before recording or loading B. When A finishes, its send path loads A again. The URL continues identifying B; later input targets A.

Evidence: the actual session implementation with a deferred fake `sendAgentMessage` printed `{"busy":true,"startB":false,"displayed":"A"}` and, after releasing A, `{"busy":false,"displayedAfterACompletes":"A"}`. Ordinary idle deep-link tests do not cover this transition.

Impact: messages and task context are attributed to the wrong conversation relative to the visible address. This violates the explicit deep-link identity requirement even though backend authorization remains intact.

Smallest fix: make navigation while a mutation is pending explicit and consistent. Either defer B as the requested route and show a blocked/empty B view until it can be loaded, or reject/revert the URL change to A with a visible explanation. Do not cancel/retry the in-flight mutation. Add a deferred-send A→B route/remount regression that verifies both final displayed identity and the next send target.

### 2. [P2] The retained reference runtime cancels real file downloads and original-image links

Location: `runninghub-clone/public/runtime.js:61`; affected generated links in `src/assetLibraryView.js:12` and `:21`.

Scenario: click the chat “下载” link or asset-library “下载文件” / “查看原图”. The real views emit ordinary `/api/files/<id>/content` anchors, but every iframe loads the reference runtime, whose blanket anchor handler calls `preventDefault()`. Text download anchors then have no replacement action. Image anchors open its local preview instead of honoring the actual link.

Evidence: loading the actual runtime in jsdom and dispatching a cancelable click on `/api/files/test/content` with `download` produced `{"downloadDefaultPrevented":true}`. The coordinator also observed no new tab when clicking an image in the isolated browser. The HTTP acceptance directly fetches file content and therefore cannot prove this click interaction.

Impact: generated files exist and the API works, but users cannot complete the promised download/open-original workflow through the integrated UI. This is an inherited runtime conflict exposed by the completed integration, rather than a newly edited runtime line.

Smallest fix: exempt deliberate application-owned download/original/preview anchors from reference-navigation interception, with a narrow same-origin API-path or explicit application-link marker contract. Add runtime-loaded DOM coverage for actual rendered chat and library anchors, preserving interception of captured reference-site links. Recheck browser download/original opening after building.

### 3. [P2] SPA fallback skips containment/hidden-target validation for index.html

Location: `1688-agent-workbench/backend/app/frontend_hosting.py:55`–`:58`.

Scenario: the selected dist's `index.html` is a symlink to a file outside that dist, or to a hidden file within it. Requesting `/index.html` resolves and checks that target correctly, but requesting `/`, `/legacy/`, or an extensionless application route checks only the requested root/path and then serves a separately constructed, unresolved `frontend_dir / 'index.html'`.

Evidence: source control flow. The existing traversal tests cover URL spellings and dotfiles but never a symlinked fallback index. No filesystem links or sensitive files were created/read to reproduce this.

Impact: the fallback route can serve data excluded by the promised containment and hidden-file policy. It requires an unsafe local build/link layout, rather than arbitrary remote creation of a file; it is still a direct policy bypass in the new static server.

Smallest fix: resolve the fallback index and apply the same containment and resolved-hidden-segment checks before `is_file`/`FileResponse`. Add isolated temporary-fixture coverage for outside and hidden index targets, and preserve a missing-index 503 plus valid-index success.

### 4. [P2] Early unsupported-suite guard intercepts ordinary conversation without creation intent

Location: `1688-agent-workbench/backend/app/services/detail_chat.py:44`–`:45`.

Scenario: a user casually says “昨天拍了三张白底照片，今天感觉不错”. `select_template` recognizes 白底 and `is_multi_image_request` recognizes 三张. The new guard returns the unsupported-suite message before the existing creation/request-intent gate, although the user never requested image generation.

Evidence: calling the actual route with that exact content and empty history returned the deterministic unsupported-suite chat response. The same sentence previously reached the later intent gate and returned `None` for normal Agent handling.

Impact: the fix for full-suite requests regresses casual chat, an explicit requirement. Mentioning previously created images can also suppress the intended conversational response while another topic is being discussed.

Smallest fix: keep suite rejection before the generic asset-workflow handoff but gate it on explicit creation/template intent or an applicable pending template request. Add a negative casual/past-tense case alongside both existing positive A+ suite cases. Do not weaken the unsupported-suite assertions or approval boundaries.

## Minor observation

[P3] `runninghub-clone/src/realChatState.js:37`: `load` does not clear the notice set by `newChat`. After New chat → history continue, a real saved conversation still displays “新对话将在发送第一条消息时保存”. Clear obsolete notice on context load; a short state regression is sufficient. This is misleading status text, not an independent readiness blocker.

## Areas that look correct

- Explicit new-dist selection, fixed shell-specific browser-login targets, preserved legacy dist, same-origin `/legacy` links and Vite proxy, loopback-only launcher and cwd-independent build paths align with the requested local integration. Missing static resources and unknown API routes stay distinct from SPA fallback. HTML is no-store. The fallback-index exception is isolated above.
- Validated conversation/message IDs are the only retained generator query fields. Idle deep links override cached selection, fetch authorized data, and do not fall back after inaccessible conversations. Source IDs survive URLs and remounts; new-chat actions clear old route identity. The busy-navigation exception is isolated above.
- The source-task dispatch bypass is at the proper boundary after `resolve_message_sources` ownership/conversation checks and pending-confirmation checks; it does not waive those checks. Explicit price visual requests are handed back to the existing orchestrator rather than weakening field contracts. Positive unsupported-suite coverage retains its original assertions and adds the verbal suite variant. The early guard still needs the intent correction above.
- The HTTP acceptance uses an ephemeral real uvicorn/FastAPI, temp SQLite, actual client/Engine/store/endpoints and substitutes external provider/OCR operations. The isolated header probe precedes login and test approval. It proves the isolated code/data flow, not browser click fidelity, real paid provider quality/cost, cloud/TLS, or multiuser deployment.

## Readiness

Do not mark Step8 fully accepted or switch the default running local service on this review alone. Resolve findings 1–4, run the focused new regressions and affected existing checks, rebuild changed frontend runtime/source, and obtain the final backend-suite result. A passing full suite does not override these independently reproduced gaps. Keep the existing legacy rollback and real-user approval boundary. No merge, push, public deployment, or paid run is requested by this review.

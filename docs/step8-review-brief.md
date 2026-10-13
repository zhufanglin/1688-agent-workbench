# 第八步最终独立复核要求

Read this first. Review only, no source/test changes, no commits, no subagents, no live service/data/key/provider access. You may write ONLY docs/step8-review-report.md. Current dirty backend HEAD remains 89552c96efd1b02893426c75383b9366e6d603e9; frontend is not Git. Do not use dirty HEAD diff as if all changes belong to Step8.

Review packages: docs/step8-review-package.md (snapshot diffs + newly added source/tests), docs/step8-review-supplement.md (latest App/pageRoutes diffs supersede earlier; routing fixes and current HTTP acceptance files). Reports: docs/step8-backend-report.md; docs/step8-routing-report.md; sibling runninghub-clone/docs/step8-progress.md and docs/local-frontend-entry.md. Source may be read to resolve integration; do not rerun the already recorded identical suites just to duplicate evidence.

Task8 requirements: integrate the approved black/green frontend locally with existing FastAPI without removing legacy dist. Login POST redirects based on explicitly selected new shell. `/legacy/` remains a same-origin rollback and all old-operation links reach it via Vite proxy or integrated backend. Missing selected new shell fails503 rather than silently falling back; missing assets/pages404; HTML no-store; filesystem containment/no hidden file exposure; API errors never replaced by SPA shell.

New conversation URL preserves only validated conversation/message IDs, reads authorized server data, not cached wrong conversation; source navigation and refresh keep source focus, new chat/sidebar new creation clear old URL; old task/approval/tool bookmarks go to explicit legacy view. Existing user interactions/visuals preserved. No auto send/approval/retry from navigation.

Launcher defaults to new dist under sibling runninghub-clone after build, `--legacy` chooses old; cwd-independent, loopback8131 only. Current-project/no-commit instructions override worktree/merge cleanup. Do not delete user builds/data.

Five preexisting Agent failures in end_to_end/message_sources/skill_entries/task_field_contracts must be fixed at true routing boundaries, not weakened assertions or approval bypasses. Verify changes in detail_chat.py/api/agent.py preserve source selection, unsupported suite handling, price-only-when-relevant and casual chat.

Actual frontend client to HTTP acceptance uses a real ephemeral uvicorn/FastAPI, tempSQLite, actual Engine/FileStore/endpoints and only provider/OCR substitutes. It refuses endpoints without the isolated header before login or any approval. This is NOT proof of real provider quality/cost. User-paid approvals remain untouched; actual cloud/TLS/multiuser deployment not in scope.

Give both spec compliance and code-quality verdicts. Findings must include severity, file:line, concrete scenario, impact, smallest fix. Review all Step8 components as an integrated whole; assess whether safe to select the new LOCAL trial shell after recorded regression gates. Current unresolved full suite status belongs in readiness, not a green assumption. Return compact findings and save fuller report. No request to merge/push/deploy. Critically evaluate requirements, not rubber-stamp them.

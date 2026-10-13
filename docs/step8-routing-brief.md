# Step8C 既有五项 Agent 路由失败修复

Read first. Current project dirty checkout. No commits, resets, paid calls, secrets/config changes, real data edits, service restarts or subagents. Main owns frontend and tests/test_frontend_http_acceptance.py; Step8A hosting files app/config.py, main.py, frontend_hosting.py, api/session.py/tests/test_frontend_hosting.py must not be overwritten.

Task: diagnose and fix the existing five test failures blocking full regression, with narrow source fixes and tests. Use systematic-debugging and TDD. Reproduced command: .venv/Scripts/python.exe -m pytest tests/test_agent_end_to_end.py tests/test_message_sources.py tests/test_skill_entries.py tests/test_task_field_contracts.py -q --tb=short -> 5 failed,20 passed.

Failures:
- test_agent_end_to_end.py::test_fake_agent_task_links_usage_groups_image_and_audits_confirmation[False]/[True], line154 body.task is None.
- test_message_sources.py::test_multiple_products_require_explicit_source_before_paid_call, line46 resolved.task None.
- test_skill_entries.py::test_full_suite_request_is_not_silently_reduced_to_preview, line90 assistant key missing.
- test_task_field_contracts.py::test_explicit_price_poster_does_require_price, line27 confirmation None.

Determine whether each is real routing/validation regression or obsolete fake fixture; prove source path and response. Do not weaken approval, source selection, actual task fields, unsupported whole-suite handling, or skip assertions just to green tests. Add focused alternate phrasings/edge checks if source change warrants. Preserve recent fixes for casual chat/topic switching and unrelated field avoidance. No broad orchestrator redesign. Use provider fakes/temp DB only; no external models.

Before editing existing files snapshot those exact files using Copy-Item to unique tempdir, for a clean review diff; use apply_patch. Report docs/step8-routing-report.md with rootcause for each failure, files exact edits, RED/GREEN evidence, focused and whole backend suite results, self-review and remaining concerns. Return short DONE/DONE_WITH_CONCERNS/BLOCKED plus report path. HEAD remains 89552c96efd1b02893426c75383b9366e6d603e9.

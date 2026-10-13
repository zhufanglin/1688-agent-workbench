# Task 9 review package

No Git diff available. Review Task 9 current implementation only:

- `backend/app/services/recovery.py`
- `backend/app/services/usage_service.py`
- `backend/app/api/usage.py`
- `backend/tests/test_security_and_recovery.py`
- `backend/tests/test_usage.py`
- `backend/tests/test_agent_end_to_end.py`

Read task-9-brief.md, task-9-report.md, progress, relevant Task4-7 invariants.

Verify restart semantics strictly: completed steps never replay; interrupted registered safe text only is retryable; running/intent/external/image/possibly_billed remains needs_attention with zero provider calls; every decision audited. Verify task/skill usage joins, current-user scoping/no resource existence leak, confirmation audit actor/action, non-invoice missing prices. Look for stale/foreign data or unsafe auto-recovery. Do not edit.

# Task 6 review package

No Git diff is available. Review current Task 6 implementation only:

- `backend/app/services/agent_image_handler.py`
- `backend/app/services/agent_orchestrator.py`
- `backend/app/services/image_service.py`
- `backend/app/services/workflow_registry.py`
- `backend/tests/test_agent_images.py`
- relevant `backend/tests/test_images.py`

Read `task-6-brief.md`, `task-6-report.md`, `progress.md`, and spec sections 8–9.

Focus on: zero calls before approval; matching scoped/versioned approval; approve-only-queues then controlled resume; dedicated non-text path; stable per-slot idempotency; exactly one ImageCall/evidence; pending review/accepted false; repeat resume no call; pre-call vs response-received persistence failures; possibly_billed no auto replay; ownership and transaction safety. Do not edit.

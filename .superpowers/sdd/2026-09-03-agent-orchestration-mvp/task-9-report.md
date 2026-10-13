# Task 9 report — recovery, audit, and usage verification

## Delivered

- Startup recovery now reads the persisted Agent cursor before classifying an
  interrupted TaskRun. Completed steps stay completed. An explicitly
  `interrupted` registered text Skill becomes `failed_retryable` and can run
  only after a user-triggered resume.
- A persisted `running` call barrier, image/action interruption, open intent
  barrier, or existing `possibly_billed` state is never downgraded. Recovery
  leaves the Task in `needs_attention`, persists `possibly_billed`, and makes
  no provider call.
- Every recovered running TaskRun and every confirmation expired at startup
  writes an AuditLog with actor `system:recovery`, a `recovery.*` action,
  target type/id, and a structured `decision_type`. The existing legacy run,
  confirmation expiry, and stale `.part` cleanup behavior remains intact.
- Usage summary/task detail APIs now apply the current user's Task ownership.
  Calls without a safely attributable Task are excluded from a user-scoped
  summary, and a foreign task detail returns the same 404 as a missing task.
- Image usage uses its completed SkillRun evidence to group under the actual
  image Skill (currently `product_image_generate`) while task grouping retains
  the owning Task ID. Existing model/day grouping and reconciliation callers
  remain compatible.
- Added a complete fake Agent acceptance flow through FastAPI, SQLite,
  ModelGateway, UsageRecorder, SkillRun, confirmation, image persistence, and
  usage APIs. Only the Ark HTTP and image-provider boundaries are fakes.

## TDD evidence

Recovery RED:

```text
python -m pytest \
  tests/test_security_and_recovery.py::test_restart_marks_only_interrupted_text_step_retryable_and_resume_skips_completed_step \
  tests/test_security_and_recovery.py::test_restart_preserves_possibly_billed_image_step_without_provider_replay -q
2 failed in 5.94s
```

Both failures were the expected missing recovery AuditLog; the old recovery
also left the safe Agent step unclassified.

Recovery GREEN after the minimal classifier/audit implementation:

```text
2 passed in 4.82s
```

Usage RED:

```text
python -m pytest \
  tests/test_usage.py::test_summary_groups_agent_usage_by_task_and_actual_skill_without_invoice_claim \
  tests/test_usage.py::test_usage_api_excludes_foreign_tasks_and_returns_404_for_foreign_detail -q
2 failed in 4.58s
```

The first failure showed image calls grouped under the workflow Task name
instead of the image Skill. The second showed both a foreign usage bucket and
foreign task detail were visible.

Usage GREEN after the evidence mapping and ownership filters:

```text
2 passed in 4.51s
```

The fake end-to-end acceptance test passed after the lower-level recovery and
usage cycles. It proves three ModelCall rows retain both `task_run_id` and
`skill_run_id`, one ImageCall belongs to the Task/TaskRun and groups under
`product_image_generate`, and confirmation approval writes actor/action-type
audit evidence.

## Verification

Required focused suite in final file state:

```text
python -m pytest tests/test_agent_end_to_end.py \
  tests/test_security_and_recovery.py tests/test_usage.py -q
17 passed in 16.55s
```

Full backend before the final test-only invariant additions:

```text
python -m pytest -q
134 passed in 43.47s
```

Compilation before the final test-only invariant additions:

```text
python -m compileall -q app tests
exit 0, no output
```

The full backend suite and compileall are rerun once more after this report is
written; final evidence is appended below.

Final full backend suite in the delivered file state:

```text
python -m pytest -q
135 passed in 55.06s
```

Final bytecode compilation in the delivered file state:

```text
python -m compileall -q app tests
exit 0, no output
```

## Files

- `backend/app/services/recovery.py`
- `backend/app/services/usage_service.py`
- `backend/app/api/usage.py`
- `backend/tests/test_security_and_recovery.py`
- `backend/tests/test_usage.py`
- `backend/tests/test_agent_end_to_end.py`

## Concerns / conservative boundaries

- A `running` text step remains `possibly_billed`; only an explicitly
  persisted `interrupted` text state is safe-retryable. This intentionally
  preserves Task 4's external-call crash barrier.
- Recovery recognizes safe text Skills from the production default registry.
  Unknown or dedicated handlers fail closed instead of being guessed safe.
- User-scoped usage cannot attribute legacy ModelCall rows that have no
  TaskRun/Task ownership link, so those rows are omitted rather than exposed.
- Usage totals remain local estimates. Missing PriceSnapshot rows contribute
  exactly zero and `estimated_cost.is_invoice_total` remains `false`.
- No Ark/provider call, frontend expansion, schema migration, subagent, or
  external network request was used.

---

## Fix round 1/5 — expired confirmations and full ownership chains

### Root causes

1. Startup expiry changed only `ConfirmationRequest.status`. A normal Agent
   confirmation has no running TaskRun, so the owning Task and current step
   remained `waiting_confirmation` forever.
2. User-scoped usage validated only the first ownership edge. ModelCall could
   point to an owned TaskRun but a foreign SkillRun; ImageCall could point to
   an owned Task and a foreign TaskRun. Later grouping followed those corrupt
   links and exposed foreign labels or attributed foreign cost to the user.

### Fixes

- Expiring a pending confirmation now moves its owning Task to
  `needs_attention`, stores the fixed safe `confirmation_expired` reason, and
  converts the current `waiting_confirmation` Agent step to
  `needs_attention`. It does not renew the gate, create another confirmation,
  resume the workflow, or call any provider. The existing recovery audit now
  records the resulting Task status.
- Usage inclusion now validates the entire supplied chain. A ModelCall with a
  TaskRun must resolve TaskRun → Task; a supplied SkillRun must belong to that
  exact TaskRun. An ImageCall's supplied TaskRun must belong to its exact
  Task. Expected current user and task detail IDs must also match. Missing or
  inconsistent chains are excluded before totals, costs, or labels are built.
- Normal unlinked legacy rows remain available only to the unscoped internal
  reconciliation path. They cannot enter a user-scoped summary.

### TDD evidence

Expired confirmation RED:

```text
python -m pytest \
  tests/test_security_and_recovery.py::test_restart_expires_waiting_confirmation_into_manual_attention_without_replay -q
1 failed in 2.05s
```

Failure: the recovered Task was still `waiting_confirmation` instead of
`needs_attention`.

Expired confirmation GREEN:

```text
1 passed in 1.48s
```

Cross-link usage RED:

```text
python -m pytest \
  tests/test_usage.py::test_usage_api_excludes_calls_with_inconsistent_ownership_chains -q
1 failed in 3.66s
```

Failure: the owned summary counted four calls instead of the two consistent
calls and followed the foreign Skill/TaskRun links.

Cross-link usage GREEN:

```text
1 passed in 2.96s
```

Final focused Task 9 suite for this fix state:

```text
python -m pytest tests/test_agent_end_to_end.py \
  tests/test_security_and_recovery.py tests/test_usage.py -q
19 passed in 9.36s
```

The full backend suite and compileall are recorded below after their final
fresh run. No Ark/provider call, frontend change, schema migration, or
subagent was used.

Final full backend suite:

```text
python -m pytest -q
137 passed in 56.55s
```

Final bytecode compilation:

```text
python -m compileall -q app tests
exit 0, no output
```

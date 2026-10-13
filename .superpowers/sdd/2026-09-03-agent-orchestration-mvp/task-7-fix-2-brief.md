### Task 7 fix round 2/5

Read all Task 7 briefs/reports, review findings, and progress.

**Important 1:** when a taskless turn resolves one scoped pending context task, derive every output field and persisted assistant structured field from that resolved task. Add a red image-confirmation test asserting non-null current step and matching step/workflow/state metadata.

**Important 2:** Agent API's Task object must use a dedicated allow-list; generic task `input`, `output`, and `error` blobs are not safe. Add a red invalid-extraction probe with a fake secret; no raw value, Pydantic `input_value`, diagnostics URL, internal host, provider detail, or raw exception may appear anywhere in Agent response or persisted assistant message. Keep server-side Task/audit diagnostics unchanged.

Allowed files: Task 7 Agent API/schema/test files and report. No frontend/unrelated legacy task API changes. Run focused, related, full backend, compileall; fakes only/no Ark/subagents. Append evidence.

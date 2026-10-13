### Narrow Task 7 API contract extension: safe asset-plan projection

Task 8 is blocked because the documented Agent `structured`/history payload has no asset-plan slots. Implement only this extension.

**Required:**
- TDD an Agent API-shaped product asset plan result/history message.
- Add an allow-listed `asset_plan` projection to safe Agent structured/task state when a product asset plan exists. Include only slot key, category/purpose, source strategy, and prompt brief needed to render a board.
- Exclude StoredFile IDs/paths/content/base64, provider IDs, raw Task input/output/error, validation artifacts, internal hosts, and secrets.
- Maintain current-user ownership and ensure taskless/no-plan turns omit or use null `asset_plan` without stale carryover.
- Preserve all existing Task7 security redactions and legacy APIs.

**Allowed:** Task 7 Agent API/schema/tests only. No frontend, provider calls, migrations, or subagents.

Run focused API/security tests, full backend, compileall; append evidence to `task-7-report.md`.

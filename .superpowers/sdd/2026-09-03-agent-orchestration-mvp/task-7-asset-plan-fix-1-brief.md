### Task 7 asset-plan extension fix round 1/5

Read extension brief/report/reviewer findings/progress.

One Important issue: Agent API/history uses generic `serialize_confirmation`, leaking raw confirmation payload. Add red test using a real/scoped pending image confirmation payload that contains fake file ID/path/base64/provider/diagnostic/idempotency values. Assert none appear anywhere in response or persisted assistant history.

Implement a dedicated allow-listed Agent confirmation projection: opaque ID/status/action type plus only safe display fields needed for card UI (summary, impact/cost/expiry/version if present). Do not modify stored confirmation/audit data or legacy confirmation APIs.

Run focused/full backend/compileall and append report. No frontend/provider/migration/subagents/Ark.

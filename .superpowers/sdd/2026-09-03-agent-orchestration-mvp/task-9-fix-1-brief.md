### Task 9 fix round 1/5

Read task-9 brief/report/review-package/reviewer findings/progress.

**Important 1:** add red restart test for waiting confirmation whose confirmation expires. After recovery: confirmation expired, owning Task `needs_attention` (or explicit terminal manual attention), safe reason + recovery audit. No provider call, no auto-renew/replay. It must not remain stuck waiting confirmation.

**Important 2:** add red usage probes with owned ModelCall/ImageCall linked to foreign/inconsistent TaskRun/SkillRun. No foreign Skill names/labels may enter current user's group_by=skill/task detail; inconsistent records are excluded or safe unassigned without foreign metadata. Verify every link chain has matching task/run/skill ownership.

Preserve normal-path data, invoice semantics, ownership 404, recovery matrix/audits. Allowed Task9 files/tests only. Run focused/full backend/compileall; fakes/no Ark/subagents. Append evidence.

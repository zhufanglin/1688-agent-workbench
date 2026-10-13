### Task 8 fix round 1/5

Read task-8-brief.md, task-8-report.md, task-8-review-package.md, Task 7 API contract, review findings, and progress.

Fix with red tests first:
1. Latest taskless structured Agent turn clears stale active task/step/confirmation/actions after history refresh.
2. Map `ImageAssetBoard` from documented structured/safe task state; prove an actual Agent API-shaped product-plan history message renders it. Do not rely on obsolete top-level `skill_name` or fabricated props.
3. With repeated historical messages for one confirmation ID, render exactly one live card/action set, on the latest matching message only.
4. At mobile width, `批准并继续` has visible accessible label; generic compact rule must not hide it.
5. If approval succeeds but resume fails, refresh authoritative history and leave no clickable stale approval card.

Preserve six safe card types, endpoint calls, no direct paid/adopt actions, legacy comparison/voice/normal chat. No backend changes unless the documented safe contract demonstrably lacks asset plan data; report a true blocker instead of inventing an interface. Run npm tests/build and append evidence to report. No subagents/real calls.

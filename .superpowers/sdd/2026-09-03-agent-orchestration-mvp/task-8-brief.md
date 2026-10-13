### Task 8: Connect the React Agent workbench to orchestrated turns

Read plan Task 8, spec, progress, and Task 7 Agent API contract before editing.

**Files:**
- Modify: `src/services/apiClient.js`, `src/hooks/useAgentConversation.js`, `src/components/agent/AgentWorkbench.jsx`, `src/components/agent/MessageTimeline.jsx`, `src/components/agent/ConfirmationCard.jsx`, `src/components/agent/ImageAssetBoard.jsx`, `src/styles.css`
- Test: `tests/apiClient.test.mjs`; create `tests/agentConversationState.test.mjs`, `tests/agentMessageRendering.test.mjs`

**Required behavior:**
- TDD client request paths for `sendAgentMessage` and `resumeTask`.
- Extract a pure `reduceAgentTurn` and cover running, waiting_confirmation, needs_attention, completed.
- Change only the Agent Workbench sending path to Agent API; preserve history loading, model comparison, voice transcription, normal message rendering.
- Refresh conversation history after every Agent turn.
- Render exactly six explicit structured types: status, question, result, confirmation, error, handoff. Escape/fallback unknown types; never render model HTML.
- Card actions: one `批准并继续`, `修改信息`, `拒绝`. Do not optimistically mark complete; wait for server. After approval response call `resumeTask()` only through safe backend state.
- Preserve centered empty state, sticky composer, responsive mobile default navigation closed, and status visible above composer without forced scroll.
- Run frontend tests and build. Use no real paid/model calls.

Do not modify backend/workflow semantics or spawn subagents. Append evidence to `task-8-report.md`.

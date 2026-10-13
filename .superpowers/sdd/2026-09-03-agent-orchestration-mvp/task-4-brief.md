### Task 4: Build the deterministic Agent orchestrator and intent route

**Files:**
- Create: `backend/app/services/agent_orchestrator.py`
- Modify: `backend/app/skills/intent_extract.py`
- Modify: `backend/app/repositories/tasks.py`
- Test: `backend/tests/test_agent_orchestrator.py`

**Interfaces:**
- Produces: `AgentOrchestrator.handle_message(conversation_id: str, user_id: str, content: str, model_mode: ModelMode, reasoning_effort: ReasoningEffort) -> AgentTurnResult`.
- Produces: `AgentOrchestrator.resume(task_id: str, user_id: str) -> AgentTurnResult`.
- Consumes: `ModelGateway`, `SkillExecutor`, `WorkflowTemplateRegistry`, `ConfirmationGate`, and conversation/task repositories.

**Required behavior:**
- Write failing orchestration tests with fake intent and fake Skill outputs.
- A recognized request creates one Task, persists AgentState, selects only an allow-listed workflow, and executes registered safe text steps.
- Unknown or ambiguous suggested Skill executes nothing and returns a clarification result.
- Process at most five steps per turn.
- Stop on completion, missing information, confirmation creation, needs-attention error, or unrecoverable failure.
- Persist stable step idempotency keys; skip completed steps; refuse automatic replay of possibly_billed; retry failed_retryable only through explicit resume.
- Advance next_step_index only after durable step output.
- `resume` uses current-user scoped task lookup.
- Keep all Task 1–3 behavior compatible.
- Run `.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py -q` from backend, then the full backend suite.

**Global constraints:**
- The model may suggest but cannot create executable Skill names, change risk, or approve actions.
- Use fakes; do not call Ark.
- Do not add API or frontend routes in this task.
- Do not implement paid image execution yet; stop at its boundary.
- Do not spawn subagents or reviewers.

**Ruling carried from Task 3:**
- The orchestrator, not `execute_in_task`, owns the final parent TaskRun completion/failure decision.

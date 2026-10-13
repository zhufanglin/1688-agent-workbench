# Task 5 report — missing fields and explicit chat confirmations

## Implementation

- Added literal-only confirmation command parsing. Only trimmed `确认执行` and
  `拒绝执行：<non-empty reason>` are accepted; acknowledgements and model prose
  remain inert.
- Added a user- and conversation-scoped pending-confirmation lookup. A pending
  chat turn resolves nothing unless exactly one pending confirmation exists.
- Added `AgentOrchestrator.handle_pending_turn(...)`. Resolution idempotency
  keys are derived from the user message ID and confirmation ID.
- Added information-gate continuation for a waiting workflow. It calls Mini
  with just the current text and requested field names, rejects unknown or
  empty extraction output, merges validated values into the existing task's
  `agent_state.entities`, increments the existing confirmation version, closes
  the information gate, and resumes the original step only after all fields are
  present.
- The Mini extraction call has a durable in-flight barrier in `Task.input_json`.
  A duplicate resume of the same in-flight message becomes `possibly_billed` /
  `needs_attention` rather than replaying the call.

## TDD evidence

1. Red — `python -m pytest tests\\test_agent_confirmations.py -q`
   after adding literal parser tests: `1 failed`; failure was the expected
   missing `parse_confirmation_command` symbol.
2. Green — the same test command: `1 passed` after the minimal parser.
3. Red — after adding zero/multiple-pending coverage: `1 failed, 1 passed`;
   failure was the expected missing `handle_pending_turn` method.
4. Green — the same test command: `2 passed` after scoped pending selection.
5. Red — after adding same-task `purchase_quantity` continuation coverage:
   `2 passed, 1 failed`; the turn returned no task because missing-field
   extraction/merge/resume did not exist.
6. Green — the same test command: `3 passed` after the minimal continuation
   implementation.

## Verification

- Focused required suite:
  `python -m pytest tests\\test_agent_confirmations.py tests\\test_confirmations.py -q`
  → `8 passed in 5.32s`.
- Task 4 orchestrator regression:
  `python -m pytest tests\\test_agent_orchestrator.py -q`
  → `31 passed in 10.21s`.
- Full backend suite:
  `python -m pytest -q`
  → `105 passed in 33.72s`.
- Bytecode compilation:
  `python -m compileall app`
  → exit code 0.

## Scope / concerns

- No HTTP routes, frontend code, Ark calls, paid image execution, or external
  adapters were added.
- Information-gate completion is limited to the existing low-risk
  `provide_information` confirmation type; paid/consequential approvals still
  require the literal backend command and a unique pending item.

## Fix round 1 — review findings

### Root cause and changes

- `handle_pending_turn` dispatched `provide_information` before parsing the
  literal command, so an explicit rejection could reach Mini. It now parses
  first and resolves `拒绝执行：<reason>` before any confirmation-type dispatch.
- Extracted values were only checked for JSON-object shape and requested key
  names. They now validate each supplied requested field with the active
  allow-listed workflow step's registered Pydantic input-field schema before
  any entity merge, confirmation update, or resume.

### TDD evidence

1. Red — added an explicit information-gate rejection test and ran
   `python -m pytest tests\\test_agent_confirmations.py -q` → `3 passed,
   1 failed`. The task incorrectly completed, proving that Mini extraction
   ran before the literal rejection.
2. Green — the same command → `4 passed` after parsing/rejecting before
   `provide_information` dispatch.
3. Red — added invalid `{"purchase_quantity":{"unexpected":"object"}}`
   extraction coverage and ran the same command → `4 passed, 1 failed`.
   The invalid object was merged and the task completed.
4. Green — the same command → `5 passed` after active-step Pydantic field
   validation; invalid values retain the pending confirmation, task state, and
   zero Skill execution.

### Fix-round verification

- Focused Task 5 and confirmation suite:
  `python -m pytest tests\\test_agent_confirmations.py tests\\test_confirmations.py -q`
  → `10 passed in 7.41s`.
- Task 4 orchestrator regression:
  `python -m pytest tests\\test_agent_orchestrator.py -q`
  → `31 passed in 11.80s`.
- Full backend suite:
  `python -m pytest -q`
  → `107 passed in 38.84s`.
- Bytecode compilation:
  `python -m compileall app`
  → exit code 0.

# Memory candidate frontend review

## Verdict

**Spec: pass. Quality: pass for the reviewed scope.** The frontend implementation correctly requires a deliberate browser confirmation before `confirmMemory`, keeps pending candidates editable/cancelable, uses optimistic versions for edit/confirm/delete, does not invoke a model, and prevents a `memory_candidate` message from clearing an existing business approval. The two original frontend findings were fixed. Final backend re-review also closes the earlier credential concern and retracts the unsupported command-negation finding; no correctness, security, or UX blocker remains in the stated scope.

## Findings

### [Resolved] An unrelated memory change silently replaced an in-progress draft

**Location:** `src/components/agent/MemoryCandidateCard.jsx:24`, with the global dispatch at `src/components/agent/MemoryCandidateCard.jsx:28`.

The listener now marks the card stale without calling `load()` (`MemoryCandidateCard.jsx:25`), preserving the draft and disabling its fieldset. The UI explicitly warns that a manual refresh will replace local edits (`MemoryCandidateCard.jsx:52`). The browser regression assertion edits the draft, dispatches the global event, verifies the value is unchanged, and verifies confirmation is disabled (`memory-candidate.browser.mjs:45-50`). Scoped re-review: resolved.

### [Resolved] Failed status refresh left stale confirm/cancel controls enabled

**Location:** `src/components/agent/MemoryCandidateCard.jsx:14-22`, `src/components/agent/MemoryCandidateCard.jsx:49-54`.

Failed reads and failed mutations now set `stale`; `run` and `confirm` both guard against stale/loading state, and the fieldset is disabled while stale (`MemoryCandidateCard.jsx:22`, `MemoryCandidateCard.jsx:27-35`, `MemoryCandidateCard.jsx:57`). Only a successful manual refresh clears stale state and reloads the server record (`MemoryCandidateCard.jsx:21`). The browser test forces a refresh failure and verifies confirmation remains disabled (`memory-candidate.browser.mjs:52-55`). Scoped re-review: resolved.

## Requirements trace

- Explicit human confirmation only: **pass**. `confirmMemory` is reachable only after form submission and acceptance of `window.confirm` (`MemoryCandidateCard.jsx:32-45`).
- Pending editable/cancelable: **pass**. Both controls exist; external change notifications preserve the draft and require a manual refresh before mutation.
- Latest server status read: **pass**. Failed freshness checks disable mutations until a successful server reload.
- No approvals lost when a candidate is generated: **pass for the stated contract**. `reduceAgentTurn` retains the previous turn for a taskless `memory_candidate`, and restoration skips that message (`agentConversationState.js:17-24`).
- No automatic model calls: **pass**. This path only calls memory CRUD/list endpoints.
- Preserve chat interactions: **pass in reviewed candidate paths**; unsaved draft state survives global change notifications.

## Test assessment

The reported browser scenarios cover explicit accept/dismiss, edit-before-confirm, cancellation, edit-conflict blocking, mobile width, global-change draft preservation, and disabling mutations after a failed freshness read. The state test covers live reduction and restoration of a pending approval. Scoped re-review confirms the new assertions correspond to the two frontend fixes. Per review constraints, tests were not rerun by the reviewer.

## Backend safety/spec review

### [Retracted] Postposed negation can be misclassified as an explicit save command

**Location:** `backend/app/services/memory_candidates.py:22-24`, `backend/app/services/memory_candidates.py:36-38`.

This finding was incorrect and is withdrawn. In `不要放进经营记忆`, `NEGATED_RE` matches `不要` followed by four intervening characters and then `记忆`, which is within its `{0,6}` window. The regression at `backend/tests/test_memory_candidates.py:159-168` verifies both this exact postfixed form and `别存到经营记忆` route to ordinary chat and create no memory. There is no demonstrated failing command in the reviewed requirements, so no broader natural-language parser is required for sign-off.

### [Resolved] Credential filtering misses common credential forms

**Location:** `backend/app/api/memories.py:14`, applied to candidates through `MemoryInput` at `backend/app/services/memory_candidates.py:102-105`.

The shared `MemoryInput` validator now rejects GitHub `ghp_`/`github_pat_` tokens, AWS access-key IDs, JWT-shaped values, PEM private-key headers, bearer values, and English/Chinese token labels (`backend/app/api/memories.py:14-21`). Direct API coverage enumerates all of those high-confidence formats (`backend/tests/test_memories.py:34-49`). Candidate-path coverage additionally verifies rejection produces no `memory_id`, stores no row, and does not echo the supplied secret (`backend/tests/test_memory_candidates.py:171-181`). This closes the reported credential persistence and disclosure risk.

### Non-blocking verification gap: duplicate test is serial, not concurrent

**Location:** implementation `backend/app/services/memory_candidates.py:65-70`; test `backend/tests/test_memory_candidates.py:84-106`.

`BEGIN IMMEDIATE` correctly serializes the lookup-and-insert critical section for the deployed SQLite database, and the lookup occurs after acquiring the lock. However, the current test sends duplicate requests sequentially, so it would pass even if the locking statement were removed. Add a two-connection concurrent-request test synchronized before candidate lookup, then assert one memory ID/row and successful or explicitly retryable outcomes. Also define equivalent uniqueness/transaction behavior before using a non-SQLite database, because the current protection is SQLite-specific.

### Backend requirements trace

- Command mis-trigger prevention: **pass for the specified cases**. Tests cover leading and postfixed negation, colloquial `别存`, capability questions, generic image-save commands, and missing labels.
- Cross-scope/user-data isolation: **pass in reviewed flow**. New explicit scopes use only the current message, inherited context uses one recent labelled user message, fields are scope allow-listed, conversation ownership is checked before extraction, and duplicate lookup includes `user_id`, `scope`, and `subject` (`memory_candidates.py:71-111`).
- Credential exclusion: **pass for the reviewed high-confidence formats**, with both direct API and candidate-path coverage and no secret echo.
- Current pending approval preserved: **pass**. The candidate response carries the pre-existing task, confirmation and actions (`agent.py:402-414`), and the test asserts their IDs/actions remain unchanged (`test_memory_candidates.py:129-140`).
- Duplicate requests/transactionality: **implementation pass for SQLite; test evidence incomplete**. The serialized section covers lookup through caller commit, but the stated test does not create lock contention.
- No model call: **pass**. Candidate extraction and return occur before orchestrator construction/dispatch (`agent.py:376-417`), with a gateway-zero-call assertion in the tests.

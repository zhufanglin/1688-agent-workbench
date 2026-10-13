# Agent Conversation History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an obvious, persistent Agent conversation-history entry with desktop rail, mobile drawer, new-conversation flow, search, safe switching, and user-scoped backend summaries.

**Architecture:** Extend the existing FastAPI conversation endpoints so the list is user-scoped, correctly ordered by activity, and includes compact summary fields. Expand `useAgentConversation` into the single source of truth for the collection and active conversation, then render one shared history panel in a desktop rail or accessible mobile drawer without moving the existing composer out of the viewport.

**Tech Stack:** React 18, Vite 8, Node test runner, FastAPI, SQLAlchemy 2, SQLite, Pytest.

**Spec:** `docs/superpowers/specs/2026-09-02-agent-conversation-history-design.md`

## Global Constraints

- Desktop history is always visible inside the Agent workbench; mobile history is opened by a clearly labeled button.
- The composer remains in the initial viewport and only the history list/conversation body scroll internally.
- Conversation access is always scoped to `request.state.user_id`; foreign IDs return 404.
- Switching never calls a model, Skill, or confirmation endpoint.
- Conversation titles are generated locally from the first user message; no extra model call.
- Existing voice, model selection, model comparison, image results, and confirmation behavior must remain intact.
- Apply every source edit with `apply_patch`.
- This directory is not a Git repository, so commit steps are recorded as not applicable.

---

### Task 1: Secure and enrich the conversation list

**Files:**
- Modify: `backend/app/api/conversations.py`
- Modify: `backend/app/repositories/conversations.py`
- Test: `backend/tests/test_conversations.py`

**Interfaces:**
- Consumes: `Conversation`, `Message`, `Task`, `ConfirmationRequest`, current request user ID.
- Produces: `ConversationRepository.get_for_user(conversation_id, user_id)`, `ConversationRepository.list_summaries(user_id)`, and list records containing `last_message_preview`, `message_count`, `pending_confirmation_count`, and `latest_task_status`.

- [ ] **Step 1: Write failing backend tests**

Add tests that create two users and assert the pilot cannot list, fetch, message, or compare the second user's conversation. Add one conversation with messages and a pending confirmation, then assert the list summary and descending activity order.

```python
def test_conversation_history_is_user_scoped_and_summarized(tmp_path):
    # create pilot and second-user conversations in the same database
    # append a user message and pending confirmation to the pilot conversation
    response = client.get('/api/conversations')
    assert [item['user_id'] for item in response.json()] == ['pilot']
    assert response.json()[0]['last_message_preview'] == '帮我比较三家供应商'
    assert response.json()[0]['message_count'] == 1
    assert response.json()[0]['pending_confirmation_count'] == 1
```

- [ ] **Step 2: Run tests and verify RED**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_conversations.py -q`

Expected: failures show cross-user data is visible and summary fields are missing.

- [ ] **Step 3: Implement scoped repository queries**

Add repository methods that filter by both ID and user ID and build summaries with batched SQLAlchemy queries. Do not call `get_conversation` once per list item.

```python
def get_for_user(self, conversation_id: str, user_id: str) -> Conversation | None:
    statement = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user_id,
    )
    return self.session.scalar(statement)
```

- [ ] **Step 4: Route every conversation endpoint through ownership checks**

Replace the unscoped `session.get(Conversation, id)` path in detail, send, and compare routes. Return 404 for missing or foreign conversations.

- [ ] **Step 5: Verify GREEN**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_conversations.py -q`

Expected: all conversation tests pass.

- [ ] **Step 6: Commit**

Not applicable: the project directory has no `.git` repository.

### Task 2: Keep titles and ordering accurate

**Files:**
- Modify: `backend/app/repositories/conversations.py`
- Modify: `backend/app/api/conversations.py`
- Test: `backend/tests/test_conversations.py`

**Interfaces:**
- Consumes: `ConversationRepository.append_message(...)`, user message content.
- Produces: `conversation_title_from_message(content: str) -> str`, explicit `Conversation.updated_at` updates, stable latest-first ordering.

- [ ] **Step 1: Write failing title and ordering tests**

```python
def test_first_message_names_conversation_and_moves_it_to_top(tmp_path):
    first = create_conversation('新对话')
    second = create_conversation('已有标题')
    send_message(first.id, '  帮我整理\n保温杯商品资料，并生成上架字段  ')
    history = client.get('/api/conversations').json()
    assert history[0]['id'] == first.id
    assert history[0]['title'] == '帮我整理 保温杯商品资料，并生成上架字段'
```

Also assert later messages do not replace a non-placeholder title and model comparison updates ordering.

- [ ] **Step 2: Run tests and verify RED**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_conversations.py -q`

Expected: placeholder title remains or updated ordering is incorrect.

- [ ] **Step 3: Implement deterministic title generation and activity touch**

```python
def conversation_title_from_message(content: str) -> str:
    normalized = ' '.join(content.split())
    return normalized if len(normalized) <= 24 else f'{normalized[:24]}…'
```

When appending conversation messages, set `conversation.updated_at = utc_now()`. On the first user message, replace only `新对话` and `1688 Agent 试用会话`.

- [ ] **Step 4: Verify GREEN**

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_conversations.py -q`

Expected: all tests pass.

- [ ] **Step 5: Commit**

Not applicable: the project directory has no `.git` repository.

### Task 3: Add collection and safe switching to the Agent hook

**Files:**
- Create: `src/data/conversationHistory.js`
- Modify: `src/hooks/useAgentConversation.js`
- Modify: `src/services/apiClient.js`
- Test: `tests/conversationHistory.test.mjs`
- Test: `tests/apiClient.test.mjs`

**Interfaces:**
- Produces: `groupConversations(conversations, now)`, `filterConversations(conversations, query)`, and Hook methods `createConversation`, `selectConversation`, `refreshConversations`.
- Consumes: enriched list response from Task 1.

- [ ] **Step 1: Write failing pure-data and API tests**

```javascript
test('history search matches title and preview and preserves newest-first order', () => {
  assert.deepEqual(filterConversations(items, '供应商').map((item) => item.id), ['newer']);
});

test('history groups today, yesterday, and earlier in local time', () => {
  assert.deepEqual(groupConversations(items, now).map((group) => group.label), ['今天', '昨天', '更早']);
});
```

Add API-client assertions for `POST /api/conversations`, list, and detail requests.

- [ ] **Step 2: Run tests and verify RED**

Run: `node --test tests/conversationHistory.test.mjs tests/apiClient.test.mjs`

Expected: module or functions are missing.

- [ ] **Step 3: Implement pure search/group helpers**

Normalize search text with `trim().toLocaleLowerCase('zh-CN')`. Group using local calendar-day boundaries while preserving input order.

- [ ] **Step 4: Extend the Hook**

Maintain `conversations`, active ID, separate list/detail/create errors, and per-conversation draft map. Use a monotonically increasing request ID stored in a ref; ignore a detail response when it is no longer the latest selection.

```javascript
const selectConversation = useCallback(async (id) => {
  if (sending || comparing || creatingConversation) return false;
  const requestId = ++selectionRequestRef.current;
  const detail = await client.getConversation(id);
  if (requestId !== selectionRequestRef.current) return false;
  setConversation(detail);
  setMessages(detail.messages || []);
  return true;
}, [client, sending, comparing, creatingConversation]);
```

After a successful send or comparison, refresh both active detail and conversation summaries.

- [ ] **Step 5: Verify GREEN**

Run: `node --test tests/conversationHistory.test.mjs tests/apiClient.test.mjs`

Expected: all selected tests pass.

- [ ] **Step 6: Commit**

Not applicable: the project directory has no `.git` repository.

### Task 4: Build the obvious desktop history rail

**Files:**
- Create: `src/components/agent/ConversationHistoryPanel.jsx`
- Create: `src/components/agent/ConversationHistoryItem.jsx`
- Modify: `src/components/agent/AgentWorkbench.jsx`
- Modify: `src/styles.css`
- Test: `tests/dashboardLayout.test.mjs`

**Interfaces:**
- Consumes: Hook collection/loading/action API from Task 3.
- Produces: `[data-od-id="conversation-history"]`, clearly visible “新建对话”, search input, grouped list, active state, pending-confirmation badge.

- [ ] **Step 1: Write failing SSR layout tests**

Render the history panel with sample summaries and assert visible labels, current selection, pending badge, search label, and new-conversation action.

```javascript
assert.match(html, /data-od-id="conversation-history"/);
assert.match(html, />新建对话</);
assert.match(html, /aria-label="搜索历史对话"/);
assert.match(html, /待确认 2/);
```

- [ ] **Step 2: Run tests and verify RED**

Run: `node --test tests/dashboardLayout.test.mjs`

Expected: history component or selector is missing.

- [ ] **Step 3: Implement focused components**

Use existing Lucide icons and application tokens. Keep each list item a real button with `aria-current="page"` when active. Disable new/switch controls while busy and expose the reason in text.

- [ ] **Step 4: Integrate desktop layout**

Inside `AgentWorkbench`, render a two-column body: 240 px history rail plus a `minmax(0, 1fr)` conversation column. Keep the composer inside the conversation column and outside its scroll region.

- [ ] **Step 5: Verify GREEN**

Run: `node --test tests/dashboardLayout.test.mjs`

Expected: all dashboard and Agent layout tests pass.

- [ ] **Step 6: Commit**

Not applicable: the project directory has no `.git` repository.

### Task 5: Add the accessible mobile history drawer

**Files:**
- Create: `src/components/agent/ConversationHistoryDrawer.jsx`
- Modify: `src/components/agent/AgentWorkbench.jsx`
- Modify: `src/styles.css`
- Test: `tests/focusTrap.test.mjs`
- Test: `tests/dashboardLayout.test.mjs`

**Interfaces:**
- Consumes: `ConversationHistoryPanel` and existing `getNextFocusIndex` helper.
- Produces: obvious “历史对话” trigger, left drawer, overlay close, `Esc` close, focus trap, and focus restoration.

- [ ] **Step 1: Write failing drawer tests**

Assert the trigger label and dialog semantics in SSR. Extend focus-helper tests for wrapping forward and backward within drawer controls.

- [ ] **Step 2: Run tests and verify RED**

Run: `node --test tests/focusTrap.test.mjs tests/dashboardLayout.test.mjs`

Expected: trigger/dialog is absent.

- [ ] **Step 3: Implement drawer behavior**

Render the shared panel content inside `role="dialog" aria-modal="true"`. Register `keydown` only while open, close on `Escape`, trap `Tab`, close on scrim click, and restore focus to the trigger.

- [ ] **Step 4: Add responsive styles**

At the existing 860 px mobile breakpoint, hide the rail and show the labeled trigger. Keep the drawer width at `min(320px, calc(100vw - 44px))`. Reset closed state on mobile entry and never reuse the desktop sidebar preference.

- [ ] **Step 5: Verify GREEN**

Run: `node --test tests/focusTrap.test.mjs tests/dashboardLayout.test.mjs`

Expected: all selected tests pass.

- [ ] **Step 6: Commit**

Not applicable: the project directory has no `.git` repository.

### Task 6: Complete integration and visual verification

**Files:**
- Modify: `design-qa.md`
- Create: `artifacts/agent-history-desktop.png`
- Create: `artifacts/agent-history-mobile.png`

**Interfaces:**
- Consumes: all preceding tasks.
- Produces: verified production build and design-QA evidence with `final result: passed`.

- [ ] **Step 1: Run the complete automated checks**

Run: `node --test --test-concurrency=1 tests/*.test.mjs`

Run: `npm run build`

Run: `backend\.venv\Scripts\python.exe -m pytest backend/tests -q`

Expected: zero failures and successful Vite build.

- [ ] **Step 2: Restart the single FastAPI service**

Stop only the known 8131 server process after validating its PID, then start `app.main:create_app --factory` on `127.0.0.1:8131`. Confirm `/api/health` and `/` return 200.

- [ ] **Step 3: Verify primary browser interactions**

In the in-app browser, test new conversation, search, switching, active state, draft restoration, pending-confirmation badge, mobile drawer, `Esc`, and model/voice controls. Confirm the document does not vertically scroll to expose the composer and console logs are empty.

- [ ] **Step 4: Run blocking design QA**

Capture desktop and mobile screenshots, compare them against the existing Agent page and approved placement, fix P0/P1/P2 findings, and update `design-qa.md` with evidence and `final result: passed`.

- [ ] **Step 5: Commit**

Not applicable: the project directory has no `.git` repository.


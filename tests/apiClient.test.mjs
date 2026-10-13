import test from 'node:test';
import assert from 'node:assert/strict';

let apiModule = null;
try {
  apiModule = await import('../src/services/apiClient.js');
} catch {}

test('API client preserves structured retryable errors', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const client = createApiClient(async () => new Response(JSON.stringify({
    error: { code: 'rate_limited', message: '稍后重试', retryable: true, details: { wait: 2 } },
  }), { status: 429, headers: { 'content-type': 'application/json' } }));

  await assert.rejects(
    () => client.sendMessage('c1', { content: '继续' }),
    (error) => error.code === 'rate_limited'
      && error.message === '稍后重试'
      && error.retryable === true
      && error.details.wait === 2
      && error.status === 429,
  );
});

test('API client sends same-origin credentials and JSON payload', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ id: 'c1' }), {
      status: 201,
      headers: { 'content-type': 'application/json' },
    });
  });

  const result = await client.createConversation({ title: '采购助手', model_mode: 'manual-luna' });

  assert.deepEqual(result, { id: 'c1' });
  assert.equal(calls[0].url, '/api/conversations');
  assert.equal(calls[0].options.credentials, 'same-origin');
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    title: '采购助手', model_mode: 'manual-luna',
  });
});

test('API client accepts an empty successful response from conversation deletion', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const client = createApiClient(async () => new Response(null, {
    status: 204,
    headers: { 'content-type': 'application/json' },
  }));

  const result = await client.deleteConversation('conversation-1');

  assert.equal(result, null);
});

test('confirmation approval sends the exact version and idempotency key', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ status: 'approved', version: 3 }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });

  await client.approveConfirmation('cf-1', { version: 3, idempotency_key: 'approve-123' });

  assert.equal(calls[0].url, '/api/confirmations/cf-1/approve');
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    version: 3, idempotency_key: 'approve-123',
  });
});

test('Agent client sends orchestrated turns to the dedicated Agent endpoint', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ actions: [] }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });
  const payload = {
    content: '规划保温杯素材',
    model_mode: 'manual-terra',
    reasoning_effort: 'low',
  };

  await client.sendAgentMessage('conversation-7', payload);

  assert.equal(calls[0].url, '/api/conversations/conversation-7/agent/messages');
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body), payload);
});

test('Agent client resumes a task only through the controlled resume endpoint', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ actions: [] }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });

  await client.resumeTask('task-9');

  assert.equal(calls[0].url, '/api/tasks/task-9/resume');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.body, undefined);
});

test('image generation sends the exact task, slot and review metadata', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ image_call_id: 'img-1', version: 1 }), {
      status: 201,
      headers: { 'content-type': 'application/json' },
    });
  });
  const payload = {
    task_id: 'task-1',
    slot_key: 'main-1',
    prompt: '白底保温杯主图',
    size: '1024x1024',
    quality: 'medium',
    reference_file_ids: ['file-1'],
  };

  await client.generateImage(payload);

  assert.equal(calls[0].url, '/api/images/generate');
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body), payload);
});

test('usage summary encodes the selected range and group', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ total_calls: 0 }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });

  await client.getUsageSummary({ start: '2026-09-01', end: '2026-09-02', groupBy: 'skill' });

  assert.equal(calls[0].url, '/api/usage/summary?start=2026-09-01&end=2026-09-02&group_by=skill');
});

test('internal login sends the access token only in the JSON request body', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { createApiClient } = apiModule;
  const calls = [];
  const client = createApiClient(async (url, options) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ authenticated: true }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });

  await client.login('private-token');

  assert.equal(calls[0].url, '/api/session');
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body), { access_token: 'private-token' });
  assert.equal(calls[0].url.includes('private-token'), false);
});

test('an expired session sends the operator back to the login page', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { handleSessionExpiry } = apiModule;
  assert.equal(typeof handleSessionExpiry, 'function', 'handleSessionExpiry should be exported');

  const replaced = [];
  globalThis.window = { location: { pathname: '/', replace: (url) => replaced.push(url) } };
  try {
    // 会话失效：把人送回登录页 —— 原来只会在某个面板里显示一行"请先登录"，
    // 外壳照常渲染，页面上没有任何回登录页的入口。
    assert.equal(handleSessionExpiry(
      { status: 401 }, { error: { code: 'session_required' } }), true);
    assert.deepEqual(replaced, ['/login.html']);
  } finally {
    delete globalThis.window;
  }
});

test('other 401s are left to the caller instead of bouncing the operator away', async () => {
  assert.ok(apiModule, 'apiClient module should exist');
  const { handleSessionExpiry } = apiModule;
  const replaced = [];
  globalThis.window = { location: { pathname: '/', replace: (url) => replaced.push(url) } };
  try {
    // 口令错这类 401 要在原地显示，不能把人无声地弹走。
    assert.equal(handleSessionExpiry(
      { status: 401 }, { error: { code: 'invalid_access_token' } }), false);
    assert.equal(handleSessionExpiry({ status: 422 }, { error: { code: 'session_required' } }), false);
    assert.deepEqual(replaced, []);
  } finally {
    delete globalThis.window;
  }
});

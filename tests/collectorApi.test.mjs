/**
 * 同行采集客户端的测试。
 *
 * 分两层，**两层都要**：
 *
 * 1. **契约层**（用假 fetch 记录请求）：路由对不对、参数有没有编码、
 *    错误有没有原样抛出来。这一层跑得快，且不需要后端在跑。
 * 2. **真实 HTTP 层**（`WORKBENCH_BACKEND` 可达时才跑）：**页面调用同一份代码**
 *    直接打真实后端。这一层才抓得住"路由写了但后端没这个接口"这类错 ——
 *    而那种错在契约层**永远是绿的**。
 *
 * 第 2 层需要会话，所以只探**不需要登录也能判断存在性**的方面：
 * 401（在墙后面）是"接口存在"的证据，404 才是"没这个路由"。
 * 这两者混起来看就会得出相反的结论，所以下面显式区分。
 */
import test from 'node:test';
import assert from 'node:assert/strict';

const { createCollectorApi, ROUTES, PHASE_LABELS, STATUS_LABELS } = await import(
  '../src/services/collectorApi.js'
);

const jsonOk = (body) => new Response(JSON.stringify(body), {
  status: 200, headers: { 'content-type': 'application/json' },
});

// ---------------------------------------------------------------- 契约层

test('发起采集打的是 POST /runs，三个参数都在体里', async () => {
  const calls = [];
  const api = createCollectorApi(async (url, options) => {
    calls.push({ url, options });
    return jsonOk({ run_id: 'run-1', status: 'queued' });
  });

  const run = await api.startRun({ industry: 'paper-box', tier: 1, rounds: 3 });
  assert.equal(run.run_id, 'run-1');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/collector/archive/runs');
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    industry: 'paper-box', tier: 1, rounds: 3,
  });
});

test('查进度按 run_id 拼路径，并且做了 URL 编码', async () => {
  const calls = [];
  const api = createCollectorApi(async (url) => {
    calls.push(url);
    return jsonOk({ run_id: 'x', status: 'running' });
  });

  await api.getRun('run 2026/09');
  assert.equal(calls[0], '/api/collector/archive/runs/run%202026%2F09');
});

test('列表查询把空参数丢掉，不发出 page=&order_by= 这种空串', async () => {
  const calls = [];
  const api = createCollectorApi(async (url) => {
    calls.push(url);
    return jsonOk({ items: [] });
  });

  await api.listOffers({ industry: 'paper-box', q: '', page_size: 50, order_by: undefined });
  assert.equal(calls[0], '/api/collector/archive?industry=paper-box&page_size=50');
});

test('后端的统一错误信封被还原成 ApiError（含 details）', async () => {
  const api = createCollectorApi(async () => new Response(JSON.stringify({
    error: {
      code: 'already_running',
      message: '已经有一次采集在跑',
      retryable: false,
      details: { run: { run_id: 'run-x' } },
    },
  }), { status: 409, headers: { 'content-type': 'application/json' } }));

  await assert.rejects(
    () => api.startRun({ industry: 'paper-box', tier: 1, rounds: 3 }),
    (error) => error.code === 'already_running'
      && error.status === 409
      // ★ 这条最重要：页面靠它"接管正在跑的那一条"，而不是让人自己去找
      && error.details.run.run_id === 'run-x',
  );
});

test('网络异常被包成可重试的 network_error', async () => {
  const api = createCollectorApi(async () => { throw new Error('boom'); });
  await assert.rejects(
    () => api.listRuns(),
    (error) => error.code === 'network_error' && error.retryable === true,
  );
});

test('刷新详情打 POST /refresh，industry 与 budget 都在体里', async () => {
  const calls = [];
  const api = createCollectorApi(async (url, options) => {
    calls.push({ url, options });
    return jsonOk({ selected: 0, deferred: 41, archive_total: 41, caveat: '' });
  });

  await api.refreshDetails({ industry: 'paper-box', budget: 12 });
  assert.equal(calls[0].url, ROUTES.refresh);
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body), { industry: 'paper-box', budget: 12 });
});

/* ★ 这条是防"以为整份都刷过了"：接口必须把「这次没轮到多少条」带回来。
   少了它，一个只刷了 5 条的档案看起来和全刷过的一模一样。 */
test('刷新回执里带着 deferred，页面才有东西可说清"还剩多少没轮到"', async () => {
  const api = createCollectorApi(async () => jsonOk({
    arrived: 5, changed_rows: 1, first_detail: 2, deferred: 36, archive_total: 41,
  }));
  const receipt = await api.refreshDetails({ industry: 'paper-box', budget: 5 });
  assert.equal(receipt.deferred, 36);
  assert.equal(receipt.arrived, 5);
});

test('阶段名与状态名都在前端翻了中文（后端只给机器名）', () => {
  for (const key of ['search', 'detail', 'archive', 'render']) {
    assert.ok(PHASE_LABELS[key], `阶段 ${key} 要有中文`);
  }
  for (const key of ['queued', 'running', 'done', 'failed', 'interrupted']) {
    assert.ok(STATUS_LABELS[key]?.label, `状态 ${key} 要有中文`);
  }
  // ★ `interrupted` 的说法必须和"失败"分得很开：它要传的是"重新发起即可"
  assert.match(STATUS_LABELS.interrupted.label, /重新发起/);
  assert.doesNotMatch(STATUS_LABELS.interrupted.label, /^失败$/);
});

test('一键启动浏览器打 POST /api/browser/launch（幂等启动）', async () => {
  const calls = [];
  const api = createCollectorApi(async (url, options) => {
    calls.push([url, options]);
    return jsonOk({ browser_available: true, reused: true, note: '浏览器已就绪' });
  });
  await api.launchBrowser();
  // tenant 显式带出去（默认 local）—— 登录态按客户隔离，路径里要看得见用的是谁
  assert.equal(calls[0][0], `${ROUTES.browserLaunch}?tenant=local`);
  assert.equal(calls[0][1].method, 'POST');
  // status 是轻量探测：GET、不导航、不起浏览器
  await api.browserStatus();
  assert.equal(calls[1][0], ROUTES.browserStatus);
  assert.equal(calls[1][1].method, undefined);
});

test('ROUTES 与实际调用一致（防止改了一处忘了另一处）', async () => {
  const calls = [];
  const api = createCollectorApi(async (url) => { calls.push(url); return jsonOk({ items: [] }); });
  await Promise.all([
    api.listPacks(), api.listRuns(), api.getStats('paper-box'), api.getAttributes('paper-box'),
  ]);
  assert.equal(calls[0], ROUTES.packs);
  assert.equal(calls[1], `${ROUTES.runs}?limit=20`);
  assert.equal(calls[2], `${ROUTES.stats}?industry=paper-box`);
  assert.equal(calls[3], `${ROUTES.attributes}?industry=paper-box`);
});

// ---------------------------------------------------------------- 真实 HTTP

const BACKEND = process.env.WORKBENCH_BACKEND || 'http://127.0.0.1:8131';

async function backendAlive() {
  try {
    const response = await fetch(`${BACKEND}/`, { signal: AbortSignal.timeout(1200) });
    return response.ok;
  } catch {
    return false;
  }
}

test('真实后端上：这些路由存在（401 或 200 都算存在，404 才是没有）', async (t) => {
  if (!(await backendAlive())) {
    t.skip(`后端 ${BACKEND} 没在跑 —— 跳过真实 HTTP 探测`);
    return;
  }
  const api = createCollectorApi(async (path, options) => (
    fetch(`${BACKEND}${path}`, options)
  ));

  const probes = [
    ['listPacks', () => api.listPacks()],
    ['listRuns', () => api.listRuns()],
    ['getStats', () => api.getStats('paper-box')],
    ['getAttributes', () => api.getAttributes('paper-box')],
    ['listOffers', () => api.listOffers({ industry: 'paper-box' })],
    // 只探 status（GET、无副作用）；launch 的 POST 会真开浏览器窗口，不进真实探测
    ['browserStatus', () => api.browserStatus()],
  ];
  for (const [name, call] of probes) {
    try {
      await call();
    } catch (error) {
      // 401 = 在会话墙后面（接口存在）；404 = 真没这个路由
      assert.notEqual(error.status, 404, `${name} 打到 404 —— 前端写的路由后端没有`);
      assert.ok(
        [401, 200, 409].includes(error.status) || error.code === 'session_required',
        `${name} 出了意料之外的错：${error.status} ${error.code}`,
      );
    }
  }
});

test('真实后端上：发起接口确实在会话墙后面（不能匿名触发展开采集）', async (t) => {
  if (!(await backendAlive())) {
    t.skip(`后端 ${BACKEND} 没在跑 —— 跳过`);
    return;
  }
  const response = await fetch(`${BACKEND}${ROUTES.runs}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ industry: 'paper-box', tier: 1, rounds: 1 }),
  });
  assert.equal(response.status, 401, '匿名必须被挡住 —— 这个接口会花配额去调外部接口');
});

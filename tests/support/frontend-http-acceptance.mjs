/**
 * 前端客户端 × 真实 HTTP 的验收探针。
 *
 * 它加载的是**页面实际使用的那几个客户端模块**（`src/services/listingApi.js`、
 * `uploadAdapter.js`、`apiClient.js`），而不是另写一套 fetch，然后对着一个真实监听的服务
 * 走完整条链路：
 *
 *   会话 → 上传两张真实 PNG → 建离线资料任务（服务端组装 media[]）→ 读回校验
 *        → 预演计划 → 申请执行 → 未审批执行必须被拒 → 审批 → 执行
 *
 * 为什么要它：这些调用原来散在 4 个组件里，组件只能在浏览器里跑，"前端 × 真实后端"
 * 这条覆盖一直是空的——旧探针调着一个早已删掉的接口（POST /api/memories，实测 405）
 * 也长期没人发现，因为它时跳时跑。现在接口契约一变，这里会当场失败。
 *
 * 用法：
 *   node tests/support/frontend-http-acceptance.mjs http://127.0.0.1:<port>
 * 环境变量：
 *   WORKBENCH_COOKIE           会话 cookie，形如 `<name>=<value>`（缺省则不带 cookie）
 *   WORKBENCH_SAMPLE_PNG_MAIN  主图用的真实 PNG 路径
 *   WORKBENCH_SAMPLE_PNG_SIDE  第二张真实 PNG 路径（必须与主图字节不同）
 *
 * 已知限制：node 没有 XMLHttpRequest，上传适配层的 XHR 由 fetch 实现一个垫片
 * （见 createFetchXhr）。网络往返、状态码、响应体、错误映射都是真的；
 * 只有"上传进度"是按响应推算出来的。
 */
import { readFileSync } from 'node:fs';
import { createHash, randomUUID } from 'node:crypto';

import { createApiClient } from '../../src/services/apiClient.js';
import { createListingApi } from '../../src/services/listingApi.js';
import { uploadFile } from '../../src/services/uploadAdapter.js';

const PASS_MARK = 'PASS: actual frontend client';

const failures = [];
const notes = [];

function check(name, condition, detail = '') {
  if (condition) {
    notes.push(`  ok   ${name}${detail ? ` · ${detail}` : ''}`);
    return true;
  }
  failures.push(`  FAIL ${name}${detail ? ` · ${detail}` : ''}`);
  return false;
}

function fail(message) {
  console.log(`FAIL: ${message}`);
  process.exit(2);
}

const baseUrl = (process.argv[2] || '').replace(/\/+$/, '');
if (!baseUrl) fail('缺少参数：服务地址，例如 http://127.0.0.1:8000');
const cookie = process.env.WORKBENCH_COOKIE || '';
const mainPng = process.env.WORKBENCH_SAMPLE_PNG_MAIN || '';
const sidePng = process.env.WORKBENCH_SAMPLE_PNG_SIDE || '';
if (!mainPng || !sidePng) fail('缺少环境变量：WORKBENCH_SAMPLE_PNG_MAIN / WORKBENCH_SAMPLE_PNG_SIDE');

const realFetch = globalThis.fetch;

/** 相对路径补成真实地址，并带上会话 cookie；其余原样透传。 */
function scopedFetch(input, options = {}) {
  const url = typeof input === 'string' && /^https?:/i.test(input) ? input : `${baseUrl}${input}`;
  const headers = { ...(options.headers || {}) };
  if (cookie) headers.cookie = cookie;
  return realFetch(url, { ...options, headers });
}

/**
 * 用 fetch 实现上传适配层需要的那一小撮 XHR 接口。
 * 只在真需要网络时才 fake——请求本身是真的发出去的。
 */
function createFetchXhr() {
  const listeners = { load: [], error: [], abort: [] };
  const uploadListeners = { progress: [] };
  let controller = new AbortController();
  let aborted = false;
  return {
    upload: {
      addEventListener: (type, handler) => {
        (uploadListeners[type] ||= []).push(handler);
      },
    },
    addEventListener: (type, handler) => {
      (listeners[type] ||= []).push(handler);
    },
    open(method, url) {
      this._method = method;
      this._url = url;
    },
    withCredentials: false,
    status: 0,
    responseText: '',
    async send(body) {
      try {
        const response = await scopedFetch(this._url, {
          method: this._method,
          body,
          signal: controller.signal,
        });
        this.status = response.status;
        this.responseText = await response.text();
        const total = Number(response.headers.get('content-length') || this.responseText.length);
        for (const handler of uploadListeners.progress || []) {
          handler({ lengthComputable: true, loaded: total, total });
        }
        for (const handler of listeners.load || []) handler();
      } catch (error) {
        for (const handler of (aborted ? listeners.abort : listeners.error) || []) handler();
      }
    },
    abort() {
      aborted = true;
      controller.abort();
    },
  };
}

function sha256Of(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function sampleFile(path, name) {
  const bytes = readFileSync(path);
  return new File([bytes], name, { type: 'image/png' });
}

async function pollRun(listing, runId, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  let receipt = await listing.getRun(runId);
  while (receipt && receipt.status === 'RUNNING' && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 250));
    receipt = await listing.getRun(runId);
  }
  return receipt;
}

async function main() {
  const api = createApiClient(scopedFetch);
  const listing = createListingApi(scopedFetch);

  // 1. 会话：客户端拿到的必须是当前用户
  const session = await api.getSession();
  check('会话可读', Boolean(session && session.user), session?.user?.id);

  // 2. 执行器状态：测试环境没有浏览器，必须是 offline，且红线在
  const status = await listing.status();
  check('执行器状态可读', Boolean(status && status.driver), `driver=${status.driver}`);
  check('未启用浏览器时不谎报可用', status.browser_available === false, `message=${status.browser_message}`);
  check('红线里有"不发布"',
    Object.values(status.red_lines || {}).some((text) => String(text).includes('发布')));

  // 3. 上传两张真实图片：走页面同一个上传适配层
  const progress = [];
  const files = [sampleFile(mainPng, 'probe-main.png'), sampleFile(sidePng, 'probe-side.png')];
  const uploaded = [];
  for (const file of files) {
    const { promise } = uploadFile(file, {
      onProgress: (value) => progress.push(value),
      xhrFactory: createFetchXhr,
    });
    uploaded.push(await promise);
  }
  check('上传两张图片都返回了 id', uploaded.every((item) => item && item.id),
    uploaded.map((item) => item.id).join(', '));
  check('上传进度回调拿到 100', progress.includes(100), `progress=${progress.join('/')}`);

  const listedIds = new Set((await api.listFiles()).map((item) => item.id));
  check('文件列表里有刚上传的两张',
    uploaded.every((item) => listedIds.has(item.id)));

  // 4. 建离线资料任务：media[] 由服务端按上传结果组装
  const draftId = 'probe-draft-0001';
  const task = await listing.createTaskFromUploads({
    file_ids: uploaded.map((item) => item.id),
    main_index: 1,
    product: {
      schema_version: 'listing.local.v1',
      platform: '1688',
      test_data: true,
      product_id: 'PROBE-ACCEPTANCE-1',
      store_name: '隔离验收店铺',
      category: '玩具/公仔玩偶',
      title: '前端探针验收商品',
      description: '由前端客户端探针通过真实 HTTP 建立，仅用于验收。',
      attributes: { 款式: '单款' },
      minimum_order: 1,
      logistics: {
        shipping_template: '按件计费模板',
        dispatch_from: '广东深圳',
        lead_time: '48小时发货',
      },
      skus: [{ id: 'PROBE-ONE', specs: { 款式: '单款' }, price: '29.90', stock: 8 }],
    },
    platform_binding: {
      draft_id: draftId,
      category_id: '122962005',
      category_name: '玩具公仔、玩偶、娃娃玩偶',
      field_map: { color_spec: '青绿色', height_spec: '25cm' },
    },
  });
  check('任务建立并带 task_id', Boolean(task && task.task_id), task?.task_id);
  check('任务资料通过校验', task.validation?.status === 'VALID',
    JSON.stringify(task.validation?.issues || []));
  check('服务端组装了两条 media 且指定了主图',
    (task.product?.media || []).length === 2
      && task.product.media.filter((m) => m.role === 'main').length === 1,
    (task.product?.media || []).map((m) => `${m.id}:${m.role}:${m.path}`).join(' | '));
  check('media 的 sha256 就是上传的字节',
    task.product.media[0].sha256 === sha256Of(mainPng)
      && task.product.media[1].sha256 === sha256Of(sidePng));
  check('平台绑定不带发布授权',
    task.platform_binding?.carries_publish_authority === false
      && task.platform_binding?.draft_id === draftId);
  check('预览地址可用', typeof task.preview_url === 'string' && task.preview_url.length > 0,
    task.preview_url);

  const reloaded = await listing.getOfflineTask(task.task_id);
  check('按 task_id 读回同一条任务',
    reloaded.task_id === task.task_id && reloaded.validation.status === 'VALID');
  check('任务列表包含这条任务',
    (await listing.listOfflineTasks()).some((item) => item.task_id === task.task_id));

  // 5. 预演：草稿号与字段都应当来自资料，默认不覆盖主图
  const plan = await listing.plan({ request_id: `probe-plan-${randomUUID()}`, task_id: task.task_id });
  check('预演的草稿号来自资料', plan.draft_id === draftId, plan.draft_id);
  check('预演无阻塞', (plan.blocked_reasons || []).length === 0, JSON.stringify(plan.blocked_reasons));
  check('字段来自人工确认过的 field_map 与 SKU',
    plan.mapping.color_spec === '青绿色' && plan.mapping.height_spec === '25cm'
      && plan.mapping.price === '29.90' && plan.mapping.stock === 8,
    JSON.stringify(plan.mapping));
  check('默认不替换草稿已有主图',
    plan.main_image_mode === 'keep' && plan.replaces_main_image === false);

  // 6. 申请执行：必须落到一张高风险确认单
  const requestId = `probe-run-${randomUUID()}`;
  const card = await listing.requestExecution({
    request_id: requestId,
    task_id: task.task_id,
  });
  check('申请表拿到确认单', Boolean(card.confirmation_id), card.confirmation_id);
  check('确认单初始是待审批', card.status === 'pending', String(card.status));
  // 风险等级与动作类型在确认单资源上（审批中心看到的就是这份）
  const confirmation = await api.getConfirmation(card.confirmation_id);
  check('确认单是高风险的写草稿动作',
    String(confirmation.risk_level).toLowerCase() === 'high'
      && confirmation.action_type === 'write_platform_draft',
    `${confirmation.risk_level}/${confirmation.action_type}`);
  check('确认单摘要里写明不会发布',
    String(confirmation.summary || '').includes('不会发布'), confirmation.summary);
  check('确认单里带上了计划与资料任务',
    Boolean(confirmation.payload?.plan?.draft_id === draftId
      && confirmation.payload?.offline_task_id === task.task_id));

  // 7. 未审批就执行 → 必须被拒（这是最关键的一条红线）
  const runBody = { request_id: requestId, task_id: task.task_id, confirmation_id: card.confirmation_id };
  let refused = null;
  try {
    await listing.runExecution(runBody);
  } catch (error) {
    refused = error;
  }
  check('未审批执行被拒', refused?.code === 'confirmation_not_approved',
    `code=${refused?.code} status=${refused?.status}`);

  // 8. 审批
  const approved = await api.approveConfirmation(card.confirmation_id, {
    version: card.confirmation_version,
    idempotency_key: randomUUID(),
  });
  check('审批通过', approved?.status === 'approved', JSON.stringify(approved?.status));

  // 9. 执行：测试环境没有浏览器，必须 BLOCKED，且绝不发布
  const created = await listing.runExecution(runBody);
  const receipt = await pollRun(listing, created.run_id);
  check('执行有回执', Boolean(receipt && receipt.run_id), receipt?.status);
  check('无浏览器时不碰页面、报 BLOCKED',
    receipt.status === 'BLOCKED' && receipt.browser_executed === false, receipt.status);
  check('未保存、未发布',
    receipt.platform_saved === false && receipt.published === false
      && receipt.publish_ready === false);
  check('没有删除过主图', receipt.replaced_main_image_url === null);
  check('回执里带上确认单号', receipt.confirmation_id === card.confirmation_id);
  check('回执里有人工清单', Array.isArray(receipt.manual_checklist) && receipt.manual_checklist.length > 0);

  // 10. 契约变更立刻可见：未知字段必须被拒，而不是被静默接受
  let rejected = null;
  try {
    await listing.plan({ request_id: 'probe-bad-1', task_id: task.task_id, publish: true });
  } catch (error) {
    rejected = error;
  }
  check('多余的 publish 字段被拒', rejected?.status === 422, `status=${rejected?.status}`);
}

try {
  await main();
} catch (error) {
  console.log(`FAIL: 探针异常中断：${error && error.stack ? error.stack : error}`);
  process.exit(1);
}

for (const line of notes) console.log(line);
for (const line of failures) console.log(line);
if (failures.length) {
  console.log(`FAIL: actual frontend client · ${failures.length} 项不满足`);
  process.exit(1);
}
console.log(`${PASS_MARK} · ${notes.length} 项断言通过 · ${baseUrl}`);
process.exit(0);

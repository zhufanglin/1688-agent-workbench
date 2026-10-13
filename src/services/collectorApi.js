/**
 * 同行采集相关接口的客户端。
 *
 * 为什么单独成文件（与 `listingApi.js` 同一个理由）：调用集中在服务端契约这一份上，
 * 于是 node 里的探针可以和**页面调用同一份代码**去打真实 HTTP ——
 * 契约一变就当场失败，而不是等到人在浏览器里点出来。
 *
 * 约定：
 * - 每个方法对应一个真实路由，参数就是请求参数，返回值就是响应体；
 * - **不做任何补全或猜测**：字段缺了就让后端报错，错误原样抛给调用方；
 * - `fetch` 可注入，测试里指到真实端口。
 */
import { ApiError, handleSessionExpiry } from './apiClient.js';

export const ROUTES = {
  // 发起 / 进度 / 结果
  runs: '/api/collector/archive/runs',
  run: (runId) => `/api/collector/archive/runs/${encodeURIComponent(runId)}`,
  packs: '/api/collector/archive/packs',
  // 档案（只读）
  offers: '/api/collector/archive',
  offer: (offerId) => `/api/collector/archive/${encodeURIComponent(offerId)}`,
  stats: '/api/collector/archive/stats',
  attributes: '/api/collector/archive/attributes',
  // 增量刷新（1.10）—— 取最久没看的那几条详情，不是整份重取
  refresh: '/api/collector/archive/refresh',
  // 专用浏览器（补录/查类目的前置）—— 幂等启动 + 轻量状态。
  // 「连不上浏览器」的报错只能说明问题，救要靠 launch。
  browserLaunch: '/api/browser/launch',
  browserStatus: '/api/browser/status',
};

/** 采集进度里出现过的阶段。**文案放前端**，后端只给机器名（`search`/`detail`/…）。
 *
 * 反过来（后端存中文）的坏处：以后想改一个字，得去改数据库里的历史行。
 */
export const PHASE_LABELS = {
  search: '搜商品',
  detail: '取详情',
  archive: '写档案',
  render: '出报告',
};

/** 运行状态的中文说法。**`interrupted` 必须和"失败"分得很开**：
 * 它要传的信息是"重新发起就行"，而"失败"要传的是"去看错误原因"——
 * 两者搞混会让人对着一次服务重启去排查故障。
 */
export const STATUS_LABELS = {
  queued: { label: '排队中', tone: 'muted' },
  running: { label: '正在采集', tone: 'running' },
  done: { label: '已完成', tone: 'ok' },
  failed: { label: '未完成', tone: 'bad' },
  interrupted: { label: '被中断（重新发起即可）', tone: 'warn' },
};

export function createCollectorApi(fetchImpl = fetch) {
  const request = async (path, options = {}) => {
    let response;
    try {
      response = await fetchImpl(path, {
        credentials: 'same-origin',
        ...options,
        headers: {
          ...(options.body ? { 'content-type': 'application/json' } : {}),
          ...options.headers,
        },
      });
    } catch (error) {
      throw new ApiError({
        code: 'network_error',
        message: error?.message || '网络连接失败',
        retryable: true,
      });
    }

    const contentType = response.headers.get('content-type') || '';
    const payload = response.status === 204 || !contentType.includes('application/json')
      ? null
      : await response.json();
    if (!response.ok) {
      handleSessionExpiry(response, payload);
      const apiError = payload?.error || {};
      throw new ApiError({
        code: apiError.code || 'request_failed',
        message: apiError.message || `请求失败（${response.status}）`,
        retryable: Boolean(apiError.retryable),
        details: apiError.details || {},
        status: response.status,
      });
    }
    return payload;
  };

  const query = (params = {}) => {
    const search = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') search.set(key, value);
    });
    const text = search.toString();
    return text ? `?${text}` : '';
  };

  return {
    listPacks: () => request(ROUTES.packs),

    startRun: ({ industry, tier, rounds }) => request(ROUTES.runs, {
      method: 'POST',
      body: JSON.stringify({ industry, tier, rounds }),
    }),
    listRuns: (limit = 20) => request(`${ROUTES.runs}${query({ limit })}`),
    getRun: (runId) => request(ROUTES.run(runId)),

    listOffers: (params = {}) => request(`${ROUTES.offers}${query(params)}`),
    getOffer: (offerId) => request(ROUTES.offer(offerId)),
    /** 刷新详情（1.10）。返回里**必须看 `deferred`** ——
     * 只报"刷了 N 条"会让人以为整份档案都刷过了。 */
    refreshDetails: ({ industry, budget }) => request(ROUTES.refresh, {
      method: 'POST',
      body: JSON.stringify({ industry, budget }),
    }),

    getStats: (industry) => request(`${ROUTES.stats}${query({ industry })}`),
    getAttributes: (industry) => request(`${ROUTES.attributes}${query({ industry })}`),

    /** 一键启动补录用的专用浏览器（幂等：活着直接复用，不会开出第二个）。
     * 返回体里的 `note` 是后端给的「下一步干嘛」，界面直接显示，
     * **不要去猜它的关键词**；想自己组织文案用结构化的 `login` 字段。 */
    launchBrowser: (tenant = 'local') => request(`${ROUTES.browserLaunch}${query({ tenant })}`, {
      method: 'POST',
    }),
    /** 轻量探测：端口上有没有活着的可调试浏览器。不启动、不导航。 */
    browserStatus: (port) => request(`${ROUTES.browserStatus}${query({ port })}`),
  };
}

export const collectorApi = createCollectorApi();

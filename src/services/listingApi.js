/**
 * 上架相关接口的客户端。
 *
 * 为什么单独成文件：这些调用原来散在 4 个组件里各自写一份 `fetch`。组件要在浏览器里
 * 才能加载（依赖 DOM），于是"前端客户端 × 真实后端"这条验收一直是空的——连探针还在
 * 调一个早已删掉的接口，也没人发现。集中到这里之后，node 里的探针可以和页面调用
 * **同一份代码**去打真实 HTTP，契约一变就会当场失败。
 *
 * 约定：
 * - 每个方法对应一个真实路由，参数就是请求体，返回值就是响应体；
 * - 不做任何补全或猜测：字段缺了就让后端报错，错误原样抛给调用方；
 * - fetch 可注入，测试里用来指到真实的监听端口。
 */
import { ApiError, handleSessionExpiry } from './apiClient.js';

export const ROUTES = {
  browserStatus: '/api/listing-browser/status',
  browserPlan: '/api/listing-browser/plan',
  browserRequests: '/api/listing-browser/requests',
  browserRuns: '/api/listing-browser/runs',
  // 类目属性清单（含平台给的可选值）：只读，用来把属性渲染成下拉，
  // 而不是让人手打 —— 平台对某些属性只认它给的词，手打的值买家筛不到。
  browserCategoryAttributes: '/api/listing-browser/category-attributes',
  // 这条草稿**那张页面**上实际有的属性。它和上面那个"类目模板"可以完全不同：
  // 模板来自"新建商品"那张表单，而写入发生在草稿页上（实测两边连属性名都不一样）。
  browserDraftAttributes: '/api/listing-browser/draft-attributes',
  // 这条草稿页上每个属性的**可选值**（要逐个点开下拉才看得到，所以单独一个入口）。
  browserDraftAttributeOptions: '/api/listing-browser/draft-attribute-options',
  offlineTasks: '/api/listing-offline/tasks',
  taskFromVerifiedPackage: '/api/listing-offline/tasks/from-verified-package',
  taskFromUploads: '/api/listing-offline/tasks/from-uploads',
  // 平台类目与标题助手：都是"帮用户填对"的接口 ——
  // 类目只从平台查出来的路径里选（手打串路径迟早打错），标题只给建议不自动填。
  assistCategories: '/api/listing-assist/categories',
  assistCategorySearch: '/api/listing-assist/categories/search',
  assistCategoryTree: '/api/listing-assist/categories/tree',
  assistDraftBinding: '/api/listing-assist/draft-binding',
  assistTitle: '/api/listing-assist/title',
  assistTitleStatus: '/api/listing-assist/title/status',
};

function messageFrom(payload, fallback) {
  const errors = payload?.error?.details?.errors;
  if (payload?.error?.code === 'validation_error' && Array.isArray(errors) && errors.length) {
    const labels = { file_ids: '商品图片', main_index: '主图序号', product: '商品资料', platform_binding: '草稿绑定', body: '提交资料' };
    return errors.map((error) => {
      const path = (error.location || []).filter((part) => part !== 'body');
      if (path[0] === 'file_ids' && /^\d+$/.test(String(path[1]))) {
        return `第${Number(path[1]) + 1}张图片的上传编号无效，请移除后重新上传`;
      }
      if (error.message?.includes('file_ids must be unique')) return '商品图片重复，请移除重复图片后提交';
      const label = path.map((part) => labels[part] || part).join(' / ') || '提交资料';
      return `${label}：${error.type === 'missing' ? '此项必填' : (error.message || '格式不正确')}`;
    }).join('；');
  }
  const detail =
    (payload && payload.error && payload.error.message) ||
    (payload && payload.detail && (payload.detail.message || payload.detail));
  return typeof detail === 'string' && detail ? detail : fallback;
}

export function createListingApi(fetchImpl = fetch) {
  const request = async (path, { method = 'GET', body } = {}) => {
    let response;
    try {
      response = await fetchImpl(path, {
        method,
        credentials: 'same-origin',
        ...(body === undefined
          ? {}
          : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
      });
    } catch (error) {
      throw new ApiError({
        code: 'network_error',
        message: (error && error.message) || '网络连接失败',
        retryable: true,
      });
    }
    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (!response.ok) {
      handleSessionExpiry(response, payload);
      throw new ApiError({
        code: (payload && payload.error && payload.error.code) || 'request_failed',
        message: messageFrom(payload, '请求未完成，请刷新核对'),
        details: (payload && payload.error && payload.error.details) || {},
        status: response.status,
      });
    }
    return payload;
  };

  return {
    // 受控浏览器执行器
    status: () => request(ROUTES.browserStatus),
    plan: (body) => request(ROUTES.browserPlan, { method: 'POST', body }),
    requestExecution: (body) => request(ROUTES.browserRequests, { method: 'POST', body }),
    runExecution: (body) => request(ROUTES.browserRuns, { method: 'POST', body }),
    getRun: (runId) => request(`${ROUTES.browserRuns}/${encodeURIComponent(runId)}`),
    // 类目属性清单：类目名走查询串（它是"包装 > 纸类包装容器 > 纸盒"这种带空格的路径）。
    categoryAttributes: (categoryName) => request(
      `${ROUTES.browserCategoryAttributes}?category_name=${encodeURIComponent(categoryName || '')}`),
    // 读草稿页上的属性：要打开/接管一个草稿标签页，可能要几秒，所以由用户显式触发。
    draftAttributes: (draftId) => request(
      `${ROUTES.browserDraftAttributes}?draft_id=${encodeURIComponent(draftId || '')}`),
    // 读这些属性的**可选值**：要逐个点开下拉（是交互、也慢），同样由用户显式点一次。
    draftAttributeOptions: (draftId) => request(
      `${ROUTES.browserDraftAttributeOptions}?draft_id=${encodeURIComponent(draftId || '')}`),
    runEvidenceBase: (runId) => `${ROUTES.browserRuns}/${encodeURIComponent(runId)}/evidence`,
    decideConfirmation: (confirmationId, decision, body) =>
      request(`/api/confirmations/${encodeURIComponent(confirmationId)}/${decision}`,
        { method: 'POST', body }),

    // 离线资料任务
    listOfflineTasks: () => request(ROUTES.offlineTasks),
    getOfflineTask: (taskId) => request(`${ROUTES.offlineTasks}/${encodeURIComponent(taskId)}`),
    taskPreviewUrl: (taskId) => `${ROUTES.offlineTasks}/${encodeURIComponent(taskId)}/preview`,
    createTaskFromUploads: (body) => request(ROUTES.taskFromUploads, { method: 'POST', body }),
    createTaskFromVerifiedPackage: () => request(ROUTES.taskFromVerifiedPackage, { method: 'POST' }),

    // 平台类目：不带 q 拿已查到的；带 q 去平台上查（会开浏览器，可能慢）
    listCategories: (q) => request(
      q ? `${ROUTES.assistCategories}?q=${encodeURIComponent(q)}` : ROUTES.assistCategories),
    searchCategories: (keyword) => request(ROUTES.assistCategorySearch,
      { method: 'POST', body: { keyword } }),
    categoryTree: () => request(ROUTES.assistCategoryTree),

    // 标题助手：只返回候选，不替用户填
    titleStatus: () => request(ROUTES.assistTitleStatus),
    suggestTitle: (body) => request(ROUTES.assistTitle, { method: 'POST', body }),

    // 平台绑定：读当前已经打开的那条草稿页（只读，不开页不导航）
    readDraftBinding: () => request(ROUTES.assistDraftBinding),
  };
}

export const listingApi = createListingApi();

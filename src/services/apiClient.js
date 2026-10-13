export class ApiError extends Error {
  constructor({ code, message, retryable = false, details = {}, status = 0 }) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.retryable = retryable;
    this.details = details;
    this.status = status;
  }
}

let redirectingToLogin = false;

/**
 * 会话失效时把人送回登录页。
 *
 * 为什么要有这个：会话有有效期，后端重启、cookie 过期都会让它失效。
 * 原来失效之后 SPA 只会在**某个面板里**显示一行"请先登录" —— 外壳照常渲染，
 * 页面上没有任何回登录页的入口，人只能刷新碰运气（实测踩到）。
 * 这里统一在 401 上兜住：哪个请求先撞上，都把人送到登录页。
 *
 * 只认 `session_required` 这一类 401（SPA 首次加载本来就走这条路）；
 * 别的 401（例如口令错误）留给调用方显示，不能把人无声地弹走。
 */
export function handleSessionExpiry(response, payload) {
  if (response?.status !== 401) return false;
  const code = payload?.error?.code || payload?.detail?.code;
  if (code !== 'session_required') return false;
  if (typeof window === 'undefined' || redirectingToLogin) return true;
  if (window.location.pathname === '/login.html') return true;
  redirectingToLogin = true;
  window.location.replace('/login.html');
  return true;
}

export function createApiClient(fetchImpl = fetch) {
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

  const json = (method, body) => ({ method, body: JSON.stringify(body) });

  return {
    getSession: () => request('/api/session'),
    login: (accessToken) => request('/api/session', json('POST', { access_token: accessToken })),
    logout: () => request('/api/session', { method: 'DELETE' }),
    createConversation: (payload) => request('/api/conversations', json('POST', payload)),
    listConversations: () => request('/api/conversations'),
    getConversation: (id) => request(`/api/conversations/${id}`),
    deleteConversation: (id) => request(`/api/conversations/${id}`, { method: 'DELETE' }),
    sendMessage: (id, payload) => request(`/api/conversations/${id}/messages`, json('POST', payload)),
    sendAgentMessage: (id, payload) => request(`/api/conversations/${id}/agent/messages`, json('POST', payload)),
    getAgentWorkStatus: (id) => request(`/api/conversations/${id}/agent/status`),
    getAgentExportUrl: (conversationId, taskId, format) => `/api/conversations/${conversationId}/agent/tasks/${taskId}/export?format=${encodeURIComponent(format)}`,
    compareModels: (id, payload) => request(`/api/conversations/${id}/compare`, json('POST', payload)),
    listModels: () => request('/api/models'),
    listTasks: () => request('/api/tasks'),
    getTask: (id) => request(`/api/tasks/${id}`),
    retryTask: (id) => request(`/api/tasks/${id}/retry`, { method: 'POST' }),
    resumeTask: (id) => request(`/api/tasks/${id}/resume`, { method: 'POST' }),
    listConfirmations: (status) => request(`/api/confirmations${status ? `?status=${encodeURIComponent(status)}` : ''}`),
    getConfirmation: (id) => request(`/api/confirmations/${id}`),
    approveConfirmation: (id, payload) => request(`/api/confirmations/${id}/approve`, json('POST', payload)),
    rejectConfirmation: (id, payload) => request(`/api/confirmations/${id}/reject`, json('POST', payload)),
    updateConfirmationInformation: (id, payload) => request(`/api/confirmations/${id}/information`, json('POST', payload)),
    generateImage: (payload) => request('/api/images/generate', json('POST', payload)),
    listImages: (taskId, slotKey) => request(`/api/images?task_id=${encodeURIComponent(taskId)}${slotKey ? `&slot_key=${encodeURIComponent(slotKey)}` : ''}`),
    acceptImage: (id) => request(`/api/images/${id}/accept`, { method: 'POST' }),
    rejectImage: (id) => request(`/api/images/${id}/reject`, { method: 'POST' }),
    getUsageSummary: ({ start, end, groupBy = 'model' }) => request(`/api/usage/summary?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&group_by=${encodeURIComponent(groupBy)}`),
    getTaskUsage: (id) => request(`/api/usage/tasks/${id}`),
    reconcileUsage: (payload) => request('/api/usage/reconcile', json('POST', payload)),
    listUsageReconciliations: () => request('/api/usage/reconciliations'),
    listAuditLogs: ({ action = '', targetType = '', page = 1, pageSize = 25 } = {}) => {
      const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
      if (action) params.set('action', action);
      if (targetType) params.set('target_type', targetType);
      return request(`/api/audit?${params.toString()}`);
    },
    listFiles: () => request('/api/files'),
    recoverBudgetTask: (id) => request(`/api/tasks/${id}/recover-budget`, {method:'POST'}),
    deleteMessage: (conversationId, id) => request(`/api/conversations/${conversationId}/messages/${id}`, {method:'DELETE'}),
    listConversationImages: (id) => request(`/api/images/conversation/${encodeURIComponent(id)}`),
    deleteFile: (id) => request(`/api/files/${id}`, { method: 'DELETE' }),
  };
}

export const apiClient = createApiClient();

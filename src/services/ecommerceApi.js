// Submit once with a stable request_id; only GET is polled. Never auto-retry paid POSTs.
async function request(path, options = {}) {
  const response = await fetch(path, { credentials: 'same-origin', ...options });
  const data = await response.json();
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(data.error?.message || (Array.isArray(detail) ? detail.map(item => item.msg).join('；') : typeof detail === 'string' ? detail :
      detail?.missing ? `后端缺少配置：${detail.missing.join(', ')}` : `请求失败 (${response.status})`));
  }
  return data;
}

export const ecommerceApi = {
  review: (id,fileId,version,decision) => request(`/api/ecommerce-jobs/${encodeURIComponent(id)}/candidates/${encodeURIComponent(fileId)}/review`, {
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({version,decision}),
  }),
  decide: (id,version,approve) => request(`/api/ecommerce-jobs/${encodeURIComponent(id)}/${approve?'approve':'reject'}`, {
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({version}),
  }),
  configuration: () => request('/api/ecommerce-jobs/configuration'),
  upload: file => {
    const body = new FormData(); body.append('file', file);
    return request('/api/files', { method: 'POST', body });
  },
  create: data => request('/api/ecommerce-jobs', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  }),
  get: id => request(`/api/ecommerce-jobs/${encodeURIComponent(id)}`),
};

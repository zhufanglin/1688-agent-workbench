async function request(path, options={}) {
  const response = await fetch(path, {credentials:'same-origin',...options});
  const data = await response.json();
  if (!response.ok) throw new Error(data?.error?.message || data?.detail?.message || (typeof data?.detail === 'string' ? data.detail : `请求未成功（${response.status}）`));
  return data;
}
export const templateApi = {
  catalog: () => request('/api/templates'),
  jobs: () => request('/api/template-jobs'),
  job: id => request(`/api/template-jobs/${encodeURIComponent(id)}`),
  prepare: data => request('/api/template-jobs', {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(data)}),
  run: id => request(`/api/template-jobs/${encodeURIComponent(id)}/run`, {method:'POST'}),
  upload: file => {const form = new FormData();form.append('file',file);return request('/api/files',{method:'POST',body:form});},
};

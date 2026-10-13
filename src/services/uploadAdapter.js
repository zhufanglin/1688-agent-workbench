import { ApiError } from './apiClient.js';

export function uploadFile(file, {
  onProgress,
  signal,
  xhrFactory = () => new XMLHttpRequest(),
} = {}) {
  const xhr = xhrFactory();
  const promise = new Promise((resolve, reject) => {
    xhr.upload.addEventListener('progress', (event) => {
      if (event.lengthComputable) onProgress?.((event.loaded / event.total) * 100);
    });
    xhr.addEventListener('load', () => {
      let payload = null;
      try { payload = xhr.responseText ? JSON.parse(xhr.responseText) : null; } catch {}
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(payload);
        return;
      }
      const apiError = payload?.error || {};
      reject(new ApiError({
        code: apiError.code || 'upload_failed',
        message: apiError.message || `上传失败（${xhr.status}）`,
        retryable: Boolean(apiError.retryable || xhr.status >= 500),
        details: apiError.details || {},
        status: xhr.status,
      }));
    });
    xhr.addEventListener('error', () => reject(new ApiError({
      code: 'network_error', message: '上传连接中断，请重试。', retryable: true,
    })));
    xhr.addEventListener('abort', () => reject(new DOMException('用户取消上传', 'AbortError')));

    const form = new FormData();
    form.append('file', file, file.name);
    xhr.open('POST', '/api/files');
    xhr.withCredentials = true;
    xhr.send(form);
  });

  const cancel = () => xhr.abort();
  if (signal) {
    if (signal.aborted) cancel();
    else signal.addEventListener('abort', cancel, { once: true });
  }
  return { promise, cancel };
}

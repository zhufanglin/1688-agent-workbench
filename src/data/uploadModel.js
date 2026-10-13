export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;
export const ACCEPTED_UPLOAD_EXTENSIONS = ['xlsx', 'xls', 'csv', 'pdf', 'docx', 'zip', 'png', 'jpg', 'jpeg', 'webp'];
export const ACCEPTED_UPLOAD_TYPES = ACCEPTED_UPLOAD_EXTENSIONS.map((extension) => `.${extension}`).join(',');

function extensionOf(name = '') {
  return name.toLowerCase().split('.').pop() || '';
}

export function validateUploadFile(file) {
  if (!file || !file.size) return { valid: false, code: 'empty', message: '文件为空，请选择包含内容的文件。' };
  if (file.size > MAX_UPLOAD_BYTES) return { valid: false, code: 'too-large', message: '文件超过 50 MB，请压缩或拆分后重试。' };
  if (!ACCEPTED_UPLOAD_EXTENSIONS.includes(extensionOf(file.name))) {
    return { valid: false, code: 'unsupported', message: '文件格式不支持，请上传表格、PDF、ZIP 或常用图片。' };
  }
  return { valid: true, code: '', message: '' };
}

export function createUploadEntry(file, id = `upload-${Date.now()}-${Math.random().toString(16).slice(2)}`) {
  const validation = validateUploadFile(file);
  return {
    id,
    file,
    name: file?.name || '未命名文件',
    size: file?.size || 0,
    extension: extensionOf(file?.name),
    status: validation.valid ? 'uploading' : 'error',
    progress: 0,
    error: validation.message,
    code: validation.code,
    retryable: false,
  };
}

export function updateUploadProgress(entry, progress) {
  const safeProgress = Math.max(0, Math.min(100, Math.round(progress)));
  return {
    ...entry,
    progress: safeProgress,
    status: safeProgress >= 100 ? 'success' : 'uploading',
    error: '',
    code: '',
    retryable: false,
  };
}

export function failUpload(entry, message = '上传失败，请检查文件后重试。', options = {}) {
  return {
    ...entry,
    status: 'error',
    error: message,
    code: options.code || 'upload-failed',
    retryable: options.retryable ?? true,
  };
}

export function retryUpload(entry) {
  return { ...entry, status: 'uploading', progress: 0, error: '', code: '', retryable: false };
}

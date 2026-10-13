import test from 'node:test';
import assert from 'node:assert/strict';

const uploadModel = await import('../src/data/uploadModel.js').catch(() => null);

test('上传模型模块存在', () => {
  assert.ok(uploadModel, '应提供独立的上传校验与状态模型');
});

test('允许常用业务资料，且单文件上限为 50 MB', () => {
  const { validateUploadFile, MAX_UPLOAD_BYTES } = uploadModel;
  for (const name of ['products.xlsx', 'items.csv', 'manual.pdf', 'photos.zip', 'main.png', 'cover.jpg', 'detail.webp']) {
    assert.deepEqual(validateUploadFile({ name, size: 1024 }), { valid: true, code: '', message: '' });
  }
  assert.equal(MAX_UPLOAD_BYTES, 50 * 1024 * 1024);
});

test('空文件、超限文件和错误格式会返回明确原因', () => {
  const { validateUploadFile, MAX_UPLOAD_BYTES } = uploadModel;
  assert.equal(validateUploadFile({ name: 'empty.csv', size: 0 }).code, 'empty');
  assert.equal(validateUploadFile({ name: 'huge.pdf', size: MAX_UPLOAD_BYTES + 1 }).code, 'too-large');
  assert.equal(validateUploadFile({ name: 'script.exe', size: 120 }).code, 'unsupported');
});

test('有效文件可推进至完成，失败后可以重试', () => {
  const { createUploadEntry, updateUploadProgress, failUpload, retryUpload } = uploadModel;
  const initial = createUploadEntry({ name: 'products.xlsx', size: 2048 }, 'file-1');
  assert.equal(initial.status, 'uploading');
  assert.equal(initial.progress, 0);

  const midway = updateUploadProgress(initial, 55);
  assert.equal(midway.status, 'uploading');
  assert.equal(midway.progress, 55);

  const complete = updateUploadProgress(midway, 100);
  assert.equal(complete.status, 'success');
  assert.equal(complete.progress, 100);

  const failed = failUpload(midway, '上传连接中断，请重试');
  assert.equal(failed.status, 'error');
  assert.equal(failed.retryable, true);
  assert.match(failed.error, /重试/);

  const retried = retryUpload(failed);
  assert.equal(retried.status, 'uploading');
  assert.equal(retried.progress, 0);
  assert.equal(retried.error, '');
});

test('无效文件直接进入不可重试的错误状态', () => {
  const { createUploadEntry } = uploadModel;
  const entry = createUploadEntry({ name: 'script.exe', size: 120 }, 'file-2');
  assert.equal(entry.status, 'error');
  assert.equal(entry.retryable, false);
  assert.match(entry.error, /格式/);
});

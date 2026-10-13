import test from 'node:test';
import assert from 'node:assert/strict';

let uploadModule = null;
try {
  uploadModule = await import('../src/services/uploadAdapter.js');
} catch {}

class FakeXhr {
  constructor() {
    this.listeners = new Map();
    this.upload = { addEventListener: (name, callback) => this.listeners.set(`upload:${name}`, callback) };
    this.status = 201;
    this.responseText = JSON.stringify({ id: 'file-1', status: 'ready' });
  }

  addEventListener(name, callback) { this.listeners.set(name, callback); }
  open(method, url) { this.method = method; this.url = url; }
  getResponseHeader() { return 'application/json'; }
  send(body) {
    this.body = body;
    this.listeners.get('upload:progress')?.({ lengthComputable: true, loaded: 5, total: 10 });
    this.listeners.get('load')?.();
  }
  abort() { this.listeners.get('abort')?.(); }
}

test('upload adapter reports network progress and returns server file metadata', async () => {
  assert.ok(uploadModule, 'uploadAdapter module should exist');
  const progress = [];
  const xhr = new FakeXhr();
  const file = new Blob(['product-data']);
  Object.defineProperty(file, 'name', { value: 'products.csv' });

  const job = uploadModule.uploadFile(file, {
    onProgress: (value) => progress.push(value),
    xhrFactory: () => xhr,
  });
  const result = await job.promise;

  assert.equal(xhr.method, 'POST');
  assert.equal(xhr.url, '/api/files');
  assert.deepEqual(progress, [50]);
  assert.deepEqual(result, { id: 'file-1', status: 'ready' });
  assert.ok(xhr.body instanceof FormData);
});

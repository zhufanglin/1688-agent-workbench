import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createListingApi } from '../src/services/listingApi.js';

// Execute the component's upload handler with state setters and a deferred transport.
const source = readFileSync(new URL('../src/components/ListingMaterialUpload.jsx', import.meta.url), 'utf8');
const handler = source.split('const addFiles = async (chosen) => {')[1].split('\n  const removeFile')[0].replace(/};\s*$/, '');
// 序号计数器：条目的 id 由 addFiles 内部的 newId() 生成，
// 这里给一个可预测的替身，好断言"每一张各自占一个主图位、顺序不乱"。
function idFactory() {
  let n = 0;
  return () => `test-id-${n += 1}`;
}
async function exercise(fail = false) {
  let files = [];
  let mainIds = [];
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  const run = new Function('chosen', 'ACCEPTED', 'MAIN_SLOTS', 'readImageSize', 'newId',
    'setFiles', 'setMainIds', 'uploadFile', 'setError',
    `return (async () => {${handler}})()`);
  const image = new Blob(['image'], { type: 'image/png' });
  const work = run([image], ['image/png'], 5, async () => ({width:800,height:800}), idFactory(),
    update => { files = update(files); }, update => { mainIds = update(mainIds); },
    () => ({promise, cancel() {}}), () => {});
  await new Promise(done => setImmediate(done));
  assert.equal(files[0].status, 'uploading', 'must not mark an unresolved upload ready');
  // 传上来的照片自动占用还没满的主图位：一组彩盒素材就是 5 张主图。
  assert.deepEqual(mainIds, [files[0].id], 'a fresh upload should take an empty main slot');
  if (fail) reject(new Error('上传失败'));
  else resolve({id:'actual-file-id',sha256:'hash'});
  await work;
  assert.equal(files[0].status, fail ? 'failed' : 'ready');
  if (!fail) assert.equal(files[0].fileId, 'actual-file-id');
  URL.revokeObjectURL(files[0].previewUrl);
}
test('listing waits for uploaded file ID', () => exercise());
test('listing handles asynchronous upload rejection', () => exercise(true));
test('listing fills main slots up to the platform limit, not beyond', async () => {
  let files = [];
  let mainIds = [];
  const run = new Function('chosen', 'ACCEPTED', 'MAIN_SLOTS', 'readImageSize', 'newId',
    'setFiles', 'setMainIds', 'uploadFile', 'setError',
    `return (async () => {${handler}})()`);
  const images = Array.from({length: 7}, () => new Blob(['image'], {type: 'image/png'}));
  await run(images, ['image/png'], 5, async () => ({width:800,height:800}), idFactory(),
    update => { files = update(files); }, update => { mainIds = update(mainIds); },
    () => ({promise: Promise.resolve({id:'f',sha256:'h'}), cancel() {}}), () => {});
  assert.equal(files.length, 7, 'all seven uploads are kept');
  assert.equal(mainIds.length, 5, '平台只有 5 个主图位');
  assert.deepEqual(mainIds, files.slice(0, 5).map(entry => entry.id));
  files.forEach(entry => URL.revokeObjectURL(entry.previewUrl));
});
test('listing shows the rejected field instead of a generic validation error', async () => {
  const api = createListingApi(async () => ({ok:false,status:422,json:async () => ({error:{
    code:'validation_error',message:'Request validation failed',details:{errors:[{
      location:['body','file_ids','0'],message:'Input should be a valid string',type:'string_type'
    }]}
  }})}));
  await assert.rejects(api.createTaskFromUploads({}), error => {
    assert.match(error.message, /第1张图片/);
    assert.match(error.message, /重新上传/);
    return true;
  });
});

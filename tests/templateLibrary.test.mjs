import test from 'node:test';
import assert from 'node:assert/strict';
import { shouldPoll, canConfirm, filterTemplates, jobStatusLabel } from '../src/data/templateLibrary.js';

test('poll only dispatched active jobs; never retry terminal or unapproved work', () => {
  assert.equal(shouldPoll({status:'queued',dispatch_started:true}), true);
  assert.equal(shouldPoll({status:'running'}), true);
  for (const status of ['completed','failed','needs_attention','waiting_confirmation']) assert.equal(shouldPoll({status,dispatch_started:true}), false);
  assert.equal(shouldPoll({status:'queued',dispatch_started:false}), false);
});

test('approval button requires a pending confirmation and unstarted job', () => {
  assert.equal(canConfirm({status:'waiting_confirmation',confirmation:{status:'pending'}}), true);
  assert.equal(canConfirm({status:'completed',confirmation:{status:'pending'}}), false);
  assert.equal(canConfirm({status:'waiting_confirmation',confirmation:{status:'approved'}}), false);
});

test('category and search combine without changing the catalog', () => {
  const items=[{name:'日光桌面',category:'scene',description:'自然光'},{name:'纯白主图',category:'main',description:'棚拍'}];
  assert.deepEqual(filterTemplates(items,'scene','自然'),[items[0]]);
  assert.deepEqual(filterTemplates(items,'main','自然'),[]);
  assert.equal(items.length,2);
  assert.match(jobStatusLabel({status:'needs_attention'}),/核对/);
});

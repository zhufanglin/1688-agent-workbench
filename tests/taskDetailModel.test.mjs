import test from 'node:test';
import assert from 'node:assert/strict';
import { taskDetailModel } from '../src/data/taskDetailModel.js';

const task = { conversation_id: 'conversation', skill_name: 'product_data_workflow', input: { agent_state: {} } };
test('only workflow states accepted by resume expose recovery', () => {
  for (const status of ['queued', 'needs_attention', 'interrupted']) {
    assert.equal(taskDetailModel({ ...task, status }).canResume, true);
  }
  for (const status of ['running', 'completed', 'failed', 'waiting_confirmation']) {
    assert.equal(taskDetailModel({ ...task, status }).canResume, false);
  }
  assert.equal(taskDetailModel({ status: 'queued' }).canResume, false);
});
test('exports require a completed workflow with an associated conversation', () => {
  assert.equal(taskDetailModel({ ...task, status: 'completed' }).canExport, true);
  assert.equal(taskDetailModel({ ...task, status: 'running' }).canExport, false);
  assert.equal(taskDetailModel({ ...task, status: 'completed', conversation_id: null }).canExport, false);
  const internal = taskDetailModel({ ...task, status: 'completed', skill_name: '__intent_route__' });
  assert.equal(internal.canExport, false);
  assert.equal(internal.internal, true);
});
test('missing fields distinguish information collection from approval', () => {
  const view = taskDetailModel({ ...task, status: 'waiting_confirmation', input: { agent_state: { missing_fields: ['颜色', '容量'] } } });
  assert.deepEqual(view.missing, ['颜色', '容量']);
  assert.match(view.hint, /补充信息/);
  assert.match(taskDetailModel({ ...task, status: 'waiting_confirmation' }).hint, /审核/);
});

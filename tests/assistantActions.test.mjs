import test from 'node:test';
import assert from 'node:assert/strict';
import { applyAssistantAction } from '../src/utils/assistantActions.js';

test('navigation changes location only to allowed project pages', () => {
  const location = { hash: '#/dashboard' };
  assert.equal(applyAssistantAction({ type: 'navigate', path: '/files' }, location), true);
  assert.equal(location.hash, '#/files');
  for (const path of ['https://1688.com', '/files?delete=1', '//evil', '/api/files']) {
    assert.equal(applyAssistantAction({ type: 'navigate', path }, location), false);
    assert.equal(location.hash, '#/files');
  }
  assert.equal(applyAssistantAction({ type: 'delete', path: '/files' }, location), false);
  assert.equal(applyAssistantAction({ type: 'navigate', path: '/creative-studio' }, location), true);
  assert.equal(location.hash, '#/creative-studio');
  assert.equal(applyAssistantAction({type:'studio_handoff',id:'a'.repeat(32)},location),true);
  assert.equal(location.hash,'#/creative-studio?handoff='+'a'.repeat(32));
  assert.equal(applyAssistantAction({type:'studio_handoff',id:'https://evil'},location),false);
});

import test from 'node:test';
import assert from 'node:assert/strict';

let agentModule = null;
try {
  agentModule = await import('../src/data/agentModel.js');
} catch {}

test('auto preview recommendation never replaces the selected manual model', () => {
  assert.ok(agentModule, 'agentModel module should exist');
  assert.equal(agentModule.applyRecommendation('manual-glm', 'auto-preview'), 'manual-glm');
});

test('reasoning choices match each model capability', () => {
  assert.ok(agentModule, 'agentModel module should exist');
  assert.deepEqual(agentModule.reasoningOptions('manual-glm'), ['low', 'high']);
});

test('model list exposes GLM-5.3 Flash as the only manual model (Doubao retired 2026-10-08)', () => {
  assert.deepEqual(agentModule.modelOptions.map((item) => item.label), [
    'GLM-5.3 Flash', '自动建议',
  ]);
  assert.equal(agentModule.modelOptions[0].value, 'manual-glm');
});

test('auto preview recommends GLM without executing or changing selection', () => {
  assert.ok(agentModule, 'agentModel module should exist');
  assert.equal(agentModule.recommendModelForText('快速提取表格字段'), 'manual-glm');
  assert.equal(agentModule.recommendModelForText('复杂异常恢复和最终审核'), 'manual-glm');
  assert.equal(agentModule.recommendModelForText('比较供应商并给出采购建议'), 'manual-glm');
});

import test from 'node:test';
import assert from 'node:assert/strict';

let usageModule = null;
try { usageModule = await import('../src/data/usageModel.js'); } catch {}

test('usage view model keeps local estimate separate from official cost', () => {
  assert.ok(usageModule, 'usageModel module should exist');
  const view = usageModule.buildUsageView({
    total_calls: 5,
    failed_calls: 1,
    failure_rate: 0.2,
    median_latency_ms: 1200,
    text: { total_tokens: 1500 },
    images: { generated_count: 2 },
    estimated_cost: { total: 0.18, currency: 'usd', is_invoice_total: false },
    groups: [{ key: 'gpt-5.6-terra', call_count: 3, text_tokens: 1500, images: 0, estimated_cost: 0.08 }],
  }, { status: 'matched', official_cost_usd: 0.2 });

  assert.equal(view.localEstimate, '$0.1800');
  assert.equal(view.officialCost, '$0.2000');
  assert.equal(view.estimateIsInvoice, false);
  assert.equal(view.failureRate, '20.0%');
});

test('usage view model handles empty pilot data', () => {
  assert.ok(usageModule, 'usageModel module should exist');
  const view = usageModule.buildUsageView(null, null);
  assert.equal(view.totalCalls, 0);
  assert.equal(view.localEstimate, '$0.0000');
  assert.equal(view.officialCost, '未对账');
  assert.deepEqual(view.groups, []);
});

test('unpriced calls cannot appear as a free total or free table row', () => {
  const view = usageModule.buildUsageView({ total_calls: 1, missing_pricing_count: 1,
    estimated_cost: { total: 0 }, groups: [{ key: 'unknown', estimated_cost: 0 }] });
  assert.equal(view.localEstimate, '价格未核验');
  assert.equal(usageModule.formatUsd(view.groups[0].estimated_cost), '价格未核验');
});

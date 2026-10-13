import test from 'node:test';
import assert from 'node:assert/strict';

let dashboardModule = null;
try {
  dashboardModule = await import('../src/data/dashboardModel.js');
} catch {
  dashboardModule = null;
}

const tasks = [
  { id: 'M-1', name: '制造业运行任务', scene: '制造业', status: 'running' },
  { id: 'M-2', name: '制造业完成任务', scene: '制造业', status: 'completed' },
  { id: 'E-1', name: '采购待确认任务', scene: '电商采购', status: 'approval' },
  { id: 'E-2', name: '采购阻断任务', scene: '电商采购', status: 'riskBlocked' },
];

const confirmations = [
  { id: 'C-M', taskId: 'M-2', status: 'pending' },
  { id: 'C-E', taskId: 'E-1', status: 'pending' },
];

test('scene switch changes shortcuts while account-wide statistics remain consistent', () => {
  assert.ok(dashboardModule, 'dashboard model module must exist');
  const { buildDashboardModel } = dashboardModule;
  const profile = { displayName: 'Lin' };
  const now = new Date(2026, 8, 1, 15, 30);

  const manufacturing = buildDashboardModel({
    scene: 'manufacturing', tasks, confirmations, profile, now,
  });
  const ecommerce = buildDashboardModel({
    scene: 'sourcing', tasks, confirmations, profile, now,
  });

  assert.deepEqual(
    manufacturing.quickActions.map((item) => item.label),
    ['整理商品资料', '准备商品上架', '同行采集', '查看任务记录'],
  );
  assert.deepEqual(
    ecommerce.quickActions.map((item) => item.label),
    ['同行采集', '准备商品上架', '生成商品素材', '查看任务记录'],
  );
  assert.equal(manufacturing.total, 4);
  assert.equal(ecommerce.total, 4);
  assert.deepEqual(manufacturing.recentTasks.map((item) => item.id), ['M-1', 'M-2', 'E-1', 'E-2']);
  assert.deepEqual(ecommerce.recentTasks.map((item) => item.id), ['M-1', 'M-2', 'E-1', 'E-2']);
  assert.equal(manufacturing.completed, 1);
  assert.equal(manufacturing.running, 1);
  assert.equal(ecommerce.pending, 2);
});

test('chat routing does not inflate business totals and pending tasks are not counted twice', () => {
  const dashboard = dashboardModule.buildDashboardModel({
    tasks: [
      { id: 'chat', skill_name: '__intent_route__', status: 'completed' },
      { id: 'business', skill_name: 'product_asset_workflow', status: 'waiting_confirmation' },
    ],
    confirmations: [{ id: 'confirm', task_id: 'business', status: 'pending' }],
  });
  assert.equal(dashboard.total, 1);
  assert.equal(dashboard.completed, 0);
  assert.equal(dashboard.attention, 1);
  assert.deepEqual(dashboard.recentTasks.map((item) => item.id), ['business']);
});

test('empty database produces no demonstration tasks or invented statistics', () => {
  const dashboard = dashboardModule.buildDashboardModel({});
  assert.equal(dashboard.total, 0);
  assert.equal(dashboard.pending, 0);
  assert.deepEqual(dashboard.recentTasks, []);
});

test('dashboard date and greeting come from runtime inputs', () => {
  assert.ok(dashboardModule, 'dashboard model module must exist');
  const { buildDashboardModel } = dashboardModule;
  const dashboard = buildDashboardModel({
    scene: 'manufacturing',
    tasks: [],
    confirmations: [],
    profile: { displayName: 'Lin' },
    now: new Date(2026, 8, 1, 15, 30),
  });

  assert.equal(dashboard.dateLabel, '9 月 1 日');
  assert.equal(dashboard.monthLabel, 'SEP · 2026');
  assert.equal(dashboard.greeting, '下午好，Lin');
});

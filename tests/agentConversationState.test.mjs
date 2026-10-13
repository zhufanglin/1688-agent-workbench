import test from 'node:test';
import assert from 'node:assert/strict';

let stateModule = null;
try {
  stateModule = await import('../src/data/agentConversationState.js');
} catch {}

const step = { step_key: 'prepare-product-data', skill_name: 'product_data_prepare', status: 'running' };
const confirmation = { id: 'confirmation-1', action_type: 'generate_paid_assets', version: 2, summary: '生成一张主图' };

test('reduceAgentTurn exposes a running task and its server-confirmed step', () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const task = { id: 'task-running', status: 'running' };

  assert.deepEqual(stateModule.reduceAgentTurn({}, { task, current_step: step, confirmation: null, actions: [] }), {
    activeTask: task,
    currentStep: step,
    pendingConfirmation: null,
    agentActions: [],
  });
});

test('reduceAgentTurn exposes a waiting confirmation without inventing completion', () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const task = { id: 'task-waiting', status: 'waiting_confirmation' };

  assert.deepEqual(stateModule.reduceAgentTurn({}, { task, current_step: { ...step, status: 'waiting_confirmation' }, confirmation, actions: [{ type: 'approve', confirmation_id: confirmation.id }] }), {
    activeTask: task,
    currentStep: { ...step, status: 'waiting_confirmation' },
    pendingConfirmation: confirmation,
    agentActions: [{ type: 'approve', confirmation_id: confirmation.id }],
  });
});

test('reduceAgentTurn exposes an attention state and its safe resume action', () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const task = { id: 'task-attention', status: 'needs_attention' };

  assert.deepEqual(stateModule.reduceAgentTurn({}, { task, current_step: { ...step, status: 'needs_attention' }, confirmation: null, actions: [{ type: 'resume', task_id: task.id }] }), {
    activeTask: task,
    currentStep: { ...step, status: 'needs_attention' },
    pendingConfirmation: null,
    agentActions: [{ type: 'resume', task_id: task.id }],
  });
});

test('reduceAgentTurn clears pending confirmation after a completed server response', () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const task = { id: 'task-complete', status: 'completed' };

  assert.deepEqual(stateModule.reduceAgentTurn({ pendingConfirmation: confirmation }, { task, current_step: null, confirmation: null, actions: [] }), {
    activeTask: task,
    currentStep: null,
    pendingConfirmation: null,
    agentActions: [],
  });
});

test('a newest taskless structured turn clears older task state after history refresh', () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const restored = stateModule.stateFromAgentMessages([
    {
      id: 'older-task',
      role: 'assistant',
      content: {
        type: 'confirmation',
        task_id: 'task-older',
        task_status: 'waiting_confirmation',
        step: step,
        confirmation,
        structured: { workflow_key: 'product_asset_workflow', agent_state: { current_step: step } },
      },
    },
    {
      id: 'newest-taskless',
      role: 'assistant',
      content: { type: 'question', text: '请说明要比较的供应商。', task_id: null, task_status: null, structured: { needs_clarification: true, asset_plan: null } },
    },
  ]);

  assert.deepEqual(restored, {
    activeTask: null,
    currentStep: null,
    pendingConfirmation: null,
    agentActions: [],
  });
});

test('asset plan mapping uses the documented structured Agent history projection', () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const mapping = stateModule.assetPlanFromAgentMessages([{
    id: 'agent-plan',
    role: 'assistant',
    content: {
      type: 'confirmation',
      task_id: 'task-assets',
      task_status: 'waiting_confirmation',
      structured: {
        asset_plan: {
          main_images: [{ slot_key: 'main-1', category: 'main_images', purpose: '主图', source_strategy: 'generate', prompt_brief: '白底保温杯主图' }],
          detail_images: [],
          sku_images: [],
        },
      },
    },
  }]);

  assert.deepEqual(mapping, {
    taskId: 'task-assets',
    plan: {
      main_images: [{ slot_key: 'main-1', category: 'main_images', purpose: '主图', source_strategy: 'generate', prompt_brief: '白底保温杯主图' }],
      detail_images: [],
      sku_images: [],
    },
  });
});

test('approval resumes with the authoritative active task ID, not confirmation task data', async () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const calls = [];
  const client = {
    approveConfirmation: async () => { calls.push('approve'); },
    resumeTask: async (taskId) => { calls.push(`resume:${taskId}`); throw new Error('resume unavailable'); },
  };

  await assert.rejects(
    () => stateModule.approveAndResumeAgentTask({
      client,
      confirmation: { id: 'confirmation-1', action_type: 'generate_paid_assets', summary: '生成素材', status: 'pending', version: 3 },
      activeTaskId: 'task-active',
      idempotencyKey: 'approve-1',
      refresh: async () => { calls.push('refresh'); },
    }),
    /resume unavailable/,
  );
  assert.deepEqual(calls, ['approve', 'resume:task-active', 'refresh']);
});

test('approval without an active task refreshes and reports a safe error without resuming', async () => {
  assert.ok(stateModule, 'agent conversation state module should exist');
  const calls = [];
  const client = {
    approveConfirmation: async () => { calls.push('approve'); },
    resumeTask: async () => { calls.push('resume'); },
  };

  await assert.rejects(
    () => stateModule.approveAndResumeAgentTask({
      client,
      confirmation: { id: 'confirmation-missing-task', action_type: 'submit_purchase', summary: '提交采购', status: 'pending', version: 1 },
      activeTaskId: null,
      idempotencyKey: 'approve-2',
      refresh: async () => { calls.push('refresh'); },
    }),
    /当前任务状态不可用/,
  );
  assert.deepEqual(calls, ['approve', 'refresh']);
});

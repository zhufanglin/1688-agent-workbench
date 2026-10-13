const emptyAgentTurn = {
  activeTask: null,
  currentStep: null,
  pendingConfirmation: null,
  agentActions: [],
};

export function currentTaskFromDetail(task) {
  return {
    id: task.id, title: task.title, status: task.status,
    workflow_key: task.skill_name, state: task.input?.agent_state || null,
    error: task.error ? { code: task.error.code } : null,
    budgetRecoveryCandidate: Boolean(task.budget_recovery_candidate),
  };
}

function latestStructuredAssistantMessage(messages) {
  return [...(Array.isArray(messages) ? messages : [])]
    .reverse()
    .find((message) => message?.role === 'assistant' && typeof message?.content?.type === 'string' && !(['memory_candidate', 'memory_query'].includes(message.content.type) && !message.content.task_id)) || null;
}

export function reduceAgentTurn(_state, response = {}) {
  if (['memory_candidate', 'memory_query'].includes(response.assistant?.content?.type) && !response.task) return _state || emptyAgentTurn;
  return {
    activeTask: response.task || null,
    currentStep: response.current_step || response.task?.state?.current_step || null,
    pendingConfirmation: response.confirmation || null,
    agentActions: Array.isArray(response.actions) ? response.actions : [],
  };
}

export function stateFromAgentMessages(messages) {
  const latest = latestStructuredAssistantMessage(messages);
  if (!latest?.content?.task_id) return emptyAgentTurn;

  const content = latest.content;
  const state = content.structured?.agent_state;
  return reduceAgentTurn(emptyAgentTurn, {
    task: {
      id: content.task_id,
      status: content.task_status,
      workflow_key: content.structured?.workflow_key || null,
      state,
    },
    current_step: content.step || state?.current_step || null,
    confirmation: content.confirmation || null,
    actions: content.confirmation?.status === 'pending'
      ? (content.confirmation.action_type === 'provide_information'
        ? [{ type: 'provide_information', confirmation_id: content.confirmation.id, missing_fields: content.confirmation.missing_fields || [] }]
        : [{ type: 'approve', confirmation_id: content.confirmation.id }, { type: 'reject', confirmation_id: content.confirmation.id }])
      : [],
  });
}

export function assetPlanFromAgentMessages(messages) {
  const latest = [...(Array.isArray(messages) ? messages : [])].reverse().find(
    (message) => message?.role === 'assistant' && message.content?.task_id && message.content?.structured?.asset_plan,
  );
  const plan = latest?.content?.structured?.asset_plan;
  if (!latest?.content?.task_id || !plan || typeof plan !== 'object') return null;
  return { taskId: latest.content.task_id, plan };
}

export function conversationAssetGroups(messages = [], images = []) {
  const groups = new Map();
  for (const message of messages) {
    const content = message?.content;
    if (message.role !== 'assistant' || !content?.task_id || !content.structured?.asset_plan) continue;
    const plan = content.structured.asset_plan;
    groups.set(content.task_id, { taskId: content.task_id, plan: {
      main_images: [...(plan.main_images || [])], detail_images: [...(plan.detail_images || [])], sku_images: [...(plan.sku_images || [])],
    } });
  }
  for (const image of images) {
    if (!image.task_id || !image.slot_key) continue;
    if (!groups.has(image.task_id)) groups.set(image.task_id, {taskId: image.task_id, plan: {main_images: [], detail_images: [], sku_images: []}});
    const plan = groups.get(image.task_id).plan;
    if ([...plan.main_images, ...plan.detail_images, ...plan.sku_images].some(slot => slot.slot_key === image.slot_key)) continue;
    const section = image.slot_key.startsWith('sku-') ? 'sku_images' : image.slot_key.startsWith('detail-') ? 'detail_images' : 'main_images';
    plan[section].push({slot_key: image.slot_key, purpose: '已保存的历史图片', prompt_brief: image.prompt || ''});
  }
  return [...groups.values()];
}

export async function approveAndResumeAgentTask({ client, confirmation, activeTaskId, idempotencyKey, refresh }) {
  await client.approveConfirmation(confirmation.id, {
    version: confirmation.version,
    idempotency_key: idempotencyKey,
  });
  try {
    if (!activeTaskId) throw new Error('确认已提交，但当前任务状态不可用，请刷新后重试。');
    return await client.resumeTask(activeTaskId);
  } finally {
    await refresh();
  }
}

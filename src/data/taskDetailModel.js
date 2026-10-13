export function taskDetailModel(task) {
  const state = task?.input?.agent_state;
  const internal = task?.skill_name === '__intent_route__';
  const missing = Array.isArray(state?.missing_fields) ? state.missing_fields : [];
  const hints = {
    queued: '任务已排队，可点击恢复执行，由系统检查下一步。',
    running: '任务正在执行，请刷新查看最新进度。',
    waiting_confirmation: missing.length ? '任务已暂停，请在原会话或确认中心补充信息。' : '任务已暂停，等待你在确认中心审核；批准前不会继续受控动作。',
    needs_attention: '任务需要处理。查看执行记录后可尝试恢复，系统会检查是否允许继续。',
    interrupted: '运行已中断，可尝试恢复；系统会核对已执行步骤，无法安全续跑时会提示。',
    failed: '本次执行失败。请回到原会话查看原因；当前重试接口尚不能完整重跑任务，请勿重复提交可能已收费的操作。',
    completed: '执行已结束。请核对结果与缺失项；完成状态不表示商品已发布或内容已经人工审核。',
  };
  return {
    internal,
    missing,
    steps: Array.isArray(state?.steps) ? state.steps : [],
    canResume: !internal && Boolean(state) && ['queued', 'needs_attention', 'interrupted'].includes(task?.status),
    canExport: !internal && Boolean(state) && task?.status === 'completed' && Boolean(task?.conversation_id),
    hint: internal ? '这是对话意图识别记录，不代表完成了一项业务或生成了交付文件。' : hints[task?.status] || '请查看原会话确认下一步。',
  };
}

export const modelOptions = [
  { value: 'manual-glm', label: 'GLM-5.3 Flash', detail: '项目助手 · 理解与调度' },
  { value: 'auto-preview', label: '自动建议', detail: '只建议，不自动调用' },
];

export function reasoningOptions(modelMode) {
  return ['low', 'high'];
}

export function applyRecommendation(selectedModelMode) {
  return selectedModelMode;
}

// 豆包三档（manual-luna/terra/sol）已于 2026-10-08 弃用，全部由 GLM-5.3 Flash 替代。
// 保留函数签名是为了不动调用方；历史会话里的旧 model_mode 仍由后端网关兼容解释。
export function recommendModelForText(text = '') {
  return 'manual-glm';
}

export function messageText(message) {
  return message?.content?.text || '';
}

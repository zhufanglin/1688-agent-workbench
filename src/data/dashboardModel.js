const sceneDefinitions = {
  manufacturing: {
    taskScene: '制造业',
    description: '聚焦商品资料、上架准备与店铺经营。',
    quickActions: [
      { label: '整理商品资料', detail: '在 Agent 中一句话发起', icon: 'file', path: '/agent' },
      { label: '准备商品上架', detail: '校验标题与属性', icon: 'listing', path: '/listing' },
      { label: '同行采集', detail: '采集同行在售商品', icon: 'search', path: '/collector' },
      { label: '查看任务记录', detail: '追踪执行进度与产出', icon: 'clipboard', path: '/tasks' },
    ],
  },
  sourcing: {
    taskScene: '电商采购',
    description: '聚焦选品、采集、素材生成与商品资料。',
    quickActions: [
      { label: '同行采集', detail: '采集同行在售商品', icon: 'search', path: '/collector' },
      { label: '准备商品上架', detail: '校验标题与属性', icon: 'listing', path: '/listing' },
      { label: '生成商品素材', detail: '在创作台生成图片', icon: 'image', path: '/creative-studio' },
      { label: '查看任务记录', detail: '追踪执行进度与产出', icon: 'clipboard', path: '/tasks' },
    ],
  },
};

const monthNames = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];

// 后端真实任务状态（backend/app/domain/enums.py TaskStatus）
const attentionStatuses = new Set(['waiting_confirmation', 'needs_attention', 'failed', 'interrupted']);
const runningStatuses = new Set(['queued', 'running']);

function formatRelativeTime(value, now) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  const diffSeconds = Math.max(0, Math.round((now.getTime() - date.getTime()) / 1000));
  if (diffSeconds < 60) return '刚刚';
  if (diffSeconds < 3600) return `${Math.floor(diffSeconds / 60)} 分钟前`;
  if (diffSeconds < 86400) return `${Math.floor(diffSeconds / 3600)} 小时前`;
  if (diffSeconds < 86400 * 30) return `${Math.floor(diffSeconds / 86400)} 天前`;
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export function buildDashboardModel({
  tasks = [],
  confirmations = [],
  scene,
  profile,
  now = new Date(),
}) {
  const definition = sceneDefinitions[scene] || sceneDefinitions.manufacturing;
  const list = (Array.isArray(tasks) ? tasks : []).filter((task) => task.skill_name !== '__intent_route__');
  const pendingConfirmations = Array.isArray(confirmations) ? confirmations : [];

  const total = list.length;
  const completed = list.filter((task) => task.status === 'completed').length;
  const running = list.filter((task) => runningStatuses.has(task.status)).length;
  const pending = pendingConfirmations.length;
  const attention = new Set([
    ...list.filter((task) => attentionStatuses.has(task.status)).map((task) => task.id),
    ...pendingConfirmations.map((item) => item.task_id || item.taskId || item.id),
  ]).size;
  const completionRate = total ? Math.round((completed / total) * 100) : 0;

  const hour = now.getHours();
  const salutation = hour < 12 ? '上午好' : hour < 18 ? '下午好' : '晚上好';
  const displayName = profile?.displayName || profile?.name || '用户';

  const recentTasks = [...list].sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0)).slice(0, 4).map((task) => ({
    id: task.id,
    name: task.title || task.skill_name || '未命名任务',
    status: task.status,
    skillName: task.skill_name,
    updated: formatRelativeTime(task.updated_at, now),
  }));

  return {
    ...definition,
    quickActions: definition.quickActions.map((item) => ({ ...item })),
    recentTasks,
    total,
    completed,
    running,
    pending,
    attention,
    completionRate,
    processed: total,
    growth: `${running} 个执行中 · ${pending} 项待确认`,
    trend: `完成率 ${completionRate}%`,
    dateLabel: `${now.getMonth() + 1} 月 ${now.getDate()} 日`,
    monthLabel: `${monthNames[now.getMonth()]} · ${now.getFullYear()}`,
    greeting: `${salutation}，${displayName}`,
  };
}

export { sceneDefinitions as dashboardSceneDefinitions };

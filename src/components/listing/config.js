// 上架浏览器执行器的展示配置表（阶段5 从 ListingBrowserRun.jsx 抽出，纯常量，无逻辑）。
// 抽出来是为了让千行组件只留流程与渲染；改文案/色调/字段清单不用再翻组件本体。

export const TONES = {
  passed: { label: '通过', color: '#0f6e56' },
  failed: { label: '未通过', color: '#a32d2d' },
  blocked: { label: '需人工', color: '#854f0b' },
  warn: { label: '需核对', color: '#854f0b' },
  skipped: { label: '未执行', color: '#5f5e5a' },
  pending: { label: '等待中', color: '#5f5e5a' },
};

export const CHECKLIST_STATES = {
  executor_blocked: { label: '执行器未代填', color: '#854f0b' },
  page_reported: { label: '平台已报错', color: '#a32d2d' },
  not_reported_now: { label: '本次未报错', color: '#5f5e5a' },
};

export const CONFIRMATION_TONES = {
  pending: { label: '待审批', color: '#854f0b' },
  approved: { label: '已通过', color: '#0f6e56' },
  rejected: { label: '已驳回', color: '#a32d2d' },
  expired: { label: '已过期', color: '#5f5e5a' },
};

// 回执状态的中文说法。**`needs_human` 必须和"失败"分得很开**：
// 它要传的信息是"别重跑，去接管浏览器"，而"失败"传的是"再试一次"——
// 两者搞混就会让人反复重试，而风控是按频率加码的。
export const STATUS_LABELS = {
  RUNNING: '正在执行',
  PASSED: '全部通过',
  PARTIAL: '部分完成（其余需人工）',
  FAILED: '未通过',
  BLOCKED: '未执行',
  NEEDS_HUMAN: '需要人工接管（请勿重跑）',
};

// 留空即采用资料里已确认的值；这里只填“本次要覆盖”的字段。
export const OVERRIDE_FIELDS = [
  ['color_spec', '颜色规格', 'text'],
  ['height_spec', '高度规格', 'text'],
  ['price', '单价（两位小数）', 'text'],
  ['stock', '可售数量', 'number'],
  ['length_cm', '长(cm)', 'number'],
  ['width_cm', '宽(cm)', 'number'],
  ['height_cm', '高(cm)', 'number'],
  ['weight_g', '重量(g)', 'number'],
];

// 「买家保障发货时间」的可选值。**由人选定，不给默认值** —— 它是商家对买家的
// 承诺，不是能从素材推导的事实。与后端 contracts.DELIVERY_TIME_OPTIONS 同一份口径；
// 后端还会再核对一次，所以这里即使写旧了也不会写出平台不认的值。
export const DELIVERY_TIME_OPTIONS = [
  '当日发', '24小时发货', '48小时发货', '72小时发货',
  '4天发货', '5天发货', '6天发货', '7天发货', '10天发货', '15天发货', '20天发货',
];

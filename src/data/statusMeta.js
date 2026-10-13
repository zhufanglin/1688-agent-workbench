// 任务/确认状态的通用文案与色调（阶段4 从 mockData.js 独立出来——这是唯一还在被真实页面
// 使用的部分；其余演示种子数据已随演示页下线归档，见 ../_archive-stage0-20261008/）。
export const statusMeta = {
  connected: { label: '连接正常', tone: 'success', hint: '账号授权与权限范围均可用' },
  waiting: { label: '等待执行', tone: 'neutral', hint: '任务已创建，等待进入调度队列' },
  queued: { label: '排队中', tone: 'info', hint: '前方还有 2 个任务，预计 3 分钟后开始' },
  running: { label: '执行中', tone: 'running', hint: '正在整理商品字段与类目属性' },
  approval: { label: '等待人工确认', tone: 'warning', hint: '外部操作已暂停，等待负责人确认' },
  paused: { label: '已暂停', tone: 'paused', hint: '任务已由操作员暂停，可继续执行' },
  waiting_confirmation: { label: '等待人工确认', tone: 'warning', hint: '外部操作已暂停，等待负责人确认' },
  needs_attention: { label: '需要关注', tone: 'danger', hint: '执行受阻或信息缺失，需要人工介入' },
  interrupted: { label: '已中断', tone: 'neutral', hint: '任务已被中断，可通过继续操作恢复' },
  loginExpired: { label: '登录失效', tone: 'danger', hint: '1688 授权已过期，需要重新连接账号' },
  riskBlocked: { label: '验证码或风控阻断', tone: 'danger', hint: '平台要求人工完成验证码后继续' },
  mismatch: { label: '店铺或类目不匹配', tone: 'warning', hint: '当前店铺没有目标类目经营权限' },
  failed: { label: '执行失败', tone: 'danger', hint: '页面响应异常，已保留执行现场' },
  retryable: { label: '可以重试', tone: 'info', hint: '失败步骤支持从断点重新执行' },
  cancelled: { label: '已取消', tone: 'neutral', hint: '任务已取消，不会继续产生外部影响' },
  completed: { label: '已完成', tone: 'success', hint: '所有步骤完成，结果已进入文件中心' },
};

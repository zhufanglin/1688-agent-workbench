export const categoryLabels = {all:'全部模板',main:'商品主图',scene:'生活场景',model:'模特上身',remix:'参考图二创',crossborder:'跨境与A+',edit:'商品编辑',detail:'详情长图', creative:'营销创意'};
export const shouldPoll = job => Boolean(job && (job.status === 'running' || (job.status === 'queued' && job.dispatch_started)));
export const canConfirm = job => Boolean(job?.status === 'waiting_confirmation' && job?.confirmation?.status === 'pending' && !job.dispatch_started);
export const filterTemplates = (items, category, query='') => items.filter(item => (category === 'all' || item.category === category) && `${item.name} ${item.description}`.includes(query.trim()));
export const jobStatusLabel = job => ({queued:job?.dispatch_started?'正在提交生成':'已确认，等待开始',running:'正在生成图片',waiting_confirmation:'等待单张确认',completed:'图片已生成 · 待人工检查',failed:'生成未完成',needs_attention:'需要核对调用结果',interrupted:'任务中断'})[job?.status] || '准备中';

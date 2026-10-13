import React from 'react';
import { Check, LoaderCircle, Sparkles } from 'lucide-react';

const STEP_LABELS = {
  'intent-extract': '识别需求',
  'prepare-product-data': '整理商品资料',
  'compare-suppliers': '对比供应商',
  'prepare-purchase-list': '编制采购清单',
  'diagnose-store': '店铺诊断',
  'prepare-listing-draft': '生成详情文案',
  'plan-product-assets': '规划素材',
  'generate-product-image': '生成商品图片',
};

const WORKFLOW_LABELS = {
  product_data_workflow: '整理商品资料',
  product_asset_workflow: '规划商品素材',
  product_image_generate: '生成商品图片',
  supplier_compare_workflow: '比较供应商',
  purchase_list_workflow: '编制采购清单',
  store_diagnosis_workflow: '店铺诊断',
};

function stepName(step) {
  if (step?.step_key && STEP_LABELS[step.step_key]) return STEP_LABELS[step.step_key];
  return step?.skill_name || step?.step_key || '';
}

export function AgentRunProgress({ task }) {
  const state = task?.state;
  const steps = Array.isArray(state?.steps) ? state.steps : [];
  const total = Number.isFinite(state?.step_count) && state.step_count > 0 ? state.step_count : steps.length;
  const doneCount = steps.filter((item) => item?.status === 'completed').length;
  const activeIndex = steps.findIndex((item) => item?.status === 'running');
  const percent = total ? Math.round((doneCount / total) * 100) : 0;
  const workflowName = WORKFLOW_LABELS[task?.workflow_key] || task?.title || '';
  const status = task?.status || 'queued';
  const allDone = total > 0 && doneCount >= total;

  return (
    <section className="agent-run-progress" role="status" aria-live="polite" aria-label="任务执行进度">
      <div className="agent-run-heading">
        <span className="agent-run-spinner"><LoaderCircle className="spin" size={15} /></span>
        <div className="agent-run-copy">
          <strong>{allDone ? '正在收尾' : steps.length ? (workflowName || '正在执行') : '正在理解需求'}</strong>
          {status === 'running' && steps.length && !allDone ? <em>当前步骤：{stepName(steps.find((item) => item?.status === 'running') || steps.find((item) => item?.status !== 'completed'))}</em> : null}
        </div>
        <span className="agent-run-percent">{total ? `已完成 ${doneCount}/${total} 步` : '准备中'}</span>
      </div>

      {steps.length ? (
        <div className="agent-run-steps">
          <p className="agent-run-note">进度按已完成步骤统计，不代表图片生成百分比；正在等待服务商结果时请勿重复提交。</p>
          <div className="agent-run-track" aria-hidden="true">
            <i style={{ width: `${Math.max(percent, steps.length && !allDone ? 2 : 0)}%` }} />
          </div>
          <ol>
            {steps.map((step, index) => {
              const isDone = step?.status === 'completed';
              const isActive = !isDone && index === (activeIndex >= 0 ? activeIndex : steps.findIndex((item) => item?.status !== 'completed'));
              return (
                <li key={step?.step_key || index} className={`agent-run-step ${isDone ? 'is-done' : isActive ? 'is-active' : ''}`}>
                  <span>{isDone ? <Check size={11} strokeWidth={3} /> : isActive ? <LoaderCircle className="spin" size={11} /> : null}</span>
                  <em>{stepName(step) || `步骤 ${index + 1}`}</em>
                </li>
              );
            })}
          </ol>
        </div>
      ) : (
        <p className="agent-run-note"><Sparkles size={12} />正在分析你的需求，规划执行步骤，通常需要几秒钟…</p>
      )}
    </section>
  );
}

export function AgentTaskRecovery({ task, busy, onResume, onBudgetRecovery, onDismiss }) {
  if (!task || !['needs_attention', 'interrupted', 'failed', 'queued'].includes(task.status)) return null;
  const steps = task.state?.steps || [];
  const uncertain = steps.some((step) => ['possibly_billed', 'running'].includes(step.status));
  const imageRetry = steps.some((step) => step.skill_name === 'product_image_generate' && step.status === 'failed_retryable');
  if (task.budgetRecoveryCandidate && !uncertain) return <section className="agent-image-error" role="status"><strong>生图被旧预算限制拦截</strong><p>资料与素材规划已保留。重新申请只创建待确认卡；经你批准后才会生图，可能产生费用。</p><button type="button" className="secondary-button compact" disabled={busy || !onBudgetRecovery} onClick={() => onBudgetRecovery(task.id)}>重新申请生图确认</button><a className="agent-export-chip" href={`#/tasks?id=${encodeURIComponent(task.id)}`}>查看任务记录</a></section>;
  return <section className="agent-image-error" role="status">
    <strong>{uncertain ? '结果不明：请先核对费用' : imageRetry ? '图片服务限流，本次已停止' : '任务等待处理'}</strong>
    <p>{uncertain ? '请求可能已被服务商处理，恢复不会重新生图。请核对服务商用量和任务记录，避免重复付费。' : imageRetry ? '没有自动重试。手动重试会再次提交相同图片请求，成功后可能产生费用。' : '请查看任务详情；只有系统允许恢复的步骤才会继续。'}</p>
    {task.error?.message ? <p>{task.error.message}</p> : null}
    {onDismiss ? <button type="button" className="agent-recovery-dismiss" onClick={onDismiss} aria-label="关闭此提醒">知道了</button> : null}
    {!uncertain && (imageRetry || task.status === 'queued') ? <button type="button" className="secondary-button compact" disabled={busy} onClick={() => onResume?.(task.id)}>{imageRetry ? '手动重试（可能产生费用）' : '继续执行'}</button> : null}
    <a className="agent-export-chip" href={`#/tasks?id=${encodeURIComponent(task.id)}`}>查看任务记录</a>
  </section>;
}

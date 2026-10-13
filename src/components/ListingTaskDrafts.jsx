import React, { useCallback, useEffect, useState } from 'react';
import { ClipboardCheck, RefreshCw, ShieldAlert } from 'lucide-react';
import { EmptyState, RiskNotice } from './UI';
import ListingBrowserRun from './ListingBrowserRun';
import ListingMaterialUpload from './ListingMaterialUpload';
import { listingApi } from '../services/listingApi.js';
import { apiClient } from '../services/apiClient';

const TASK_TONES = {
  OFFLINE_READY: { label: '资料就绪', color: '#0f6e56' },
  BLOCKED: { label: '资料受阻', color: '#a32d2d' },
  VALIDATING: { label: '校验中', color: '#854f0b' },
};

const SIX_STEPS = [
  { key: 'upload', label: '传资料' },
  { key: 'request', label: '申请' },
  { key: 'approve', label: '批准' },
  { key: 'run', label: '写草稿' },
  { key: 'manual', label: '补三项' },
  { key: 'publish', label: '发布' },
];

/**
 * 六步进度推导。口径见 LISTING-UI-PROMPT.md 附录 A；
 * 字段全部实测存在（任务对象 + 确认单列表），没有一个是猜的。
 * state 取值：done（已完成）/ current（当前可做）/ todo（还没到）/ blocked（资料有问题）。
 */
const deriveSteps = (task, confs) => {
  const valid = task.validation?.status === 'VALID';
  const bound = Boolean(task.platform_binding?.present);
  const pending = confs.some((item) => item.status === 'pending');
  const approved = confs.some((item) => item.status === 'approved');
  const ran = (task.browser?.run_count || 0) > 0 || Boolean(task.platform_saved);
  const gateOk = valid && bound;
  return SIX_STEPS.map((step) => {
    let state = 'todo';
    if (step.key === 'upload') state = 'done';
    else if (step.key === 'request') state = !gateOk ? 'blocked' : (pending || approved || ran ? 'done' : 'current');
    else if (step.key === 'approve') state = approved ? 'done' : pending ? 'current' : (!gateOk ? 'blocked' : 'todo');
    else if (step.key === 'run') state = task.platform_saved ? 'done' : ran ? 'done' : (approved ? 'current' : 'todo');
    else if (step.key === 'manual') state = task.platform_saved ? 'current' : 'todo';
    return { ...step, state };
  });
};

/** 选中任务后，详情区顶部那颗「下一步」主按钮 —— 任何时刻只指一件事。 */
const nextAction = (task, confs) => {
  if (task.validation?.status !== 'VALID') {
    return { label: '先补资料（见下方原因）', kind: 'none' };
  }
  if (!task.platform_binding?.present) {
    return { label: '先补平台绑定（见下方原因）', kind: 'none' };
  }
  const pending = confs.some((item) => item.status === 'pending');
  const approved = confs.some((item) => item.status === 'approved');
  if (pending) return { label: '去批准确认单', kind: 'link', href: '#/confirmations' };
  if (!task.platform_saved) {
    return { label: approved ? '滚动到执行器，开始写草稿' : '滚动到执行器，先申请执行', kind: 'scroll' };
  }
  return { label: '查看回执与发布前人工清单', kind: 'scroll' };
};

/**
 * 真实上架任务 → 写店铺草稿。
 *
 * 与页面下方的演示批次表不同：这里列的是离线模块里真实存在的任务，
 * 它们带着平台绑定（草稿号、类目、已确认字段），可以真的驱动浏览器执行器。
 */
export default function ListingTaskDrafts() {
  const [tasks, setTasks] = useState(null);
  const [confirmations, setConfirmations] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (keepSelection = true) => {
    setError('');
    try {
      // 任务和确认单分开取：确认单按 task_id 归到任务上，进度链才有 ②③ 的状态。
      // 确认单取不到不挡任务列表 —— 进度链的 ②③ 显示为「未知」，其余照常。
      const [data, confirms] = await Promise.all([
        listingApi.listOfflineTasks(),
        apiClient.listConfirmations().catch(() => []),
      ]);
      setTasks(data);
      setConfirmations(Array.isArray(confirms) ? confirms : []);
      setSelectedId((current) => {
        if (keepSelection && current && data.some((item) => item.task_id === current)) return current;
        return data.length ? data[0].task_id : null;
      });
    } catch (err) {
      setError(err.message);
      setTasks([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const importPackage = async () => {
    setError('');
    setBusy(true);
    try {
      const task = await listingApi.createTaskFromVerifiedPackage();
      await load(false);
      setSelectedId(task.task_id);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const selected = (tasks || []).find((item) => item.task_id === selectedId) || null;
  const selectedConfs = selected
    ? confirmations.filter((item) => item.task_id === selected.task_id)
    : [];
  const selectedSteps = selected ? deriveSteps(selected, selectedConfs) : [];
  const selectedNext = selected ? nextAction(selected, selectedConfs) : null;
  const scrollToExecutor = () => {
    document
      .querySelector('[aria-label="受控浏览器执行器"]')
      ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  useEffect(()=>{
    window.dispatchEvent(new CustomEvent('workbench:assistant-context',{detail:{route:'/listing',
      data:selected?{task_id:selected.task_id,title:selected.product.title,validation:selected.validation.status,
        category:selected.platform_binding.category_name,platform_saved:selected.platform_saved,
        note:'已保存商品资料，不含尚未提交的表单改动；不是执行授权。'}:null}}));
    return()=>window.dispatchEvent(new CustomEvent('workbench:assistant-context',{detail:{route:'/listing',data:null}}));
  },[selected]);

  const blockedCount = (tasks || []).filter(
    (item) => item.validation?.status !== 'VALID' || !item.platform_binding?.present,
  ).length;

  return (
    <div className="listing-live-workspace" data-od-id="listing-task-drafts" aria-label="真实上架任务">
      <div className="listing-live-overview"><div><ClipboardCheck size={22}/><span><strong>{tasks===null?'—':tasks.length}</strong> 资料任务</span></div><div><span><strong>{(tasks||[]).filter(t=>t.validation.status==='VALID').length}</strong> 校验通过</span></div>{blockedCount?<div><span><strong>{blockedCount}</strong> 资料需补充</span></div>:null}<span className="pipeline-safety"><ShieldAlert size={15}/>仅写草稿，不发布</span></div>
      {error ? <p role="alert" style={{ color: '#a32d2d' }}>{error}</p> : null}

      <div className="listing-task-toolbar">
        <button className="secondary-button" onClick={() => load()} disabled={busy}>
          <RefreshCw size={16} />刷新任务
        </button>
        {import.meta.env?.DEV ? (
          <button className="secondary-button" onClick={importPackage} disabled={busy}>
            <ClipboardCheck size={16} />用已验证测试资料创建任务（开发用）
          </button>
        ) : null}
      </div>

      <ListingMaterialUpload
        onCreated={(task) => {
          load(false).then(() => setSelectedId(task.task_id));
        }}
      />

      {tasks === null ? <p>正在读取资料任务…</p> : null}

      {tasks && !tasks.length ? (
        <EmptyState
          title="还没有资料任务"
          description="点上方「展开上传」，上传商品照片并填写必要信息，就会建立第一个资料任务。"
        />
      ) : null}

      <div className="listing-task-columns"><aside className="listing-task-picker"><header><span>02 / 选择任务</span><h2>商品资料任务</h2></header>{(tasks||[]).map(task=>{const steps = deriveSteps(task, confirmations.filter((item) => item.task_id === task.task_id)); return <button key={task.task_id} className={`listing-task-card ${selectedId===task.task_id?'is-selected':''}`} aria-pressed={selectedId===task.task_id} aria-label={`选择任务 ${task.task_id}`} onClick={()=>setSelectedId(task.task_id)}><span className="listing-task-symbol"><ClipboardCheck size={20}/></span><div><strong>{task.product.title}</strong><span className={`listing-task-validation ${task.validation.status==='VALID'?'is-ready':'is-blocked'}`}>{task.validation.status==='VALID'?'资料就绪':'资料需补充'}</span><div className="listing-progress" aria-label="上架进度">{steps.map(step=><span key={step.key} className={`listing-progress-step is-${step.state}`}>{step.label}</span>)}</div><small>{task.platform_saved?'已保存过草稿':task.browser.run_count?`${task.browser.run_count} 次执行记录`:'尚未执行'} · {new Date(task.created_at).toLocaleDateString('zh-CN')}</small></div></button>;})}{tasks&&!tasks.length&&<p className="listing-section-help">上传商品资料后，任务会显示在这里。</p>}</aside><div className="listing-task-editor">
      {selected ? (
        <>
          {selectedNext && selectedNext.kind !== 'none' ? (
            <div className="listing-next-row" data-od-id="listing-next-action">
              <span className="listing-progress" aria-label="上架进度">
                {selectedSteps.map((step) => (
                  <span key={step.key} className={`listing-progress-step is-${step.state}`}>{step.label}</span>
                ))}
              </span>
              {selectedNext.kind === 'link' ? (
                <a className="primary-button" href={selectedNext.href}>{selectedNext.label}</a>
              ) : (
                <button className="primary-button" onClick={scrollToExecutor}>{selectedNext.label}</button>
              )}
            </div>
          ) : null}
          {selected.validation.status !== 'VALID' ? (
            <RiskNotice title="这个任务的资料未通过校验">
              执行会被拦下：{(selected.validation.issues || []).join('；')}
            </RiskNotice>
          ) : null}
          {!selected.platform_binding.present ? (
            <RiskNotice title="这个任务没有平台绑定">
              资料里没有 platform_binding，执行器取不到草稿编号，需要先在资料侧补上。
            </RiskNotice>
          ) : null}
          {/* 运行结束后刷新任务列表：新建草稿时执行器会把草稿号回填进资料任务，
              列表不重读的话卡片上还写着"尚未执行 / 类目待核对"。 */}
          <ListingBrowserRun taskId={selected.task_id} onRunFinished={() => load()} />
        </>
      ) : null}
      </div></div>
    </div>
  );
}

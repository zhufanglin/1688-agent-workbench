import React, { useCallback, useEffect, useState } from 'react';
import { ClipboardCheck, RefreshCw, ShieldAlert } from 'lucide-react';
import { EmptyState, RiskNotice } from './UI';
import ListingBrowserRun from './ListingBrowserRun';
import ListingMaterialUpload from './ListingMaterialUpload';
import { listingApi } from '../services/listingApi.js';

const TASK_TONES = {
  OFFLINE_READY: { label: '资料就绪', color: '#0f6e56' },
  BLOCKED: { label: '资料受阻', color: '#a32d2d' },
  VALIDATING: { label: '校验中', color: '#854f0b' },
};

/**
 * 真实上架任务 → 写店铺草稿。
 *
 * 与页面下方的演示批次表不同：这里列的是离线模块里真实存在的任务，
 * 它们带着平台绑定（草稿号、类目、已确认字段），可以真的驱动浏览器执行器。
 */
export default function ListingTaskDrafts() {
  const [tasks, setTasks] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (keepSelection = true) => {
    setError('');
    try {
      const data = await listingApi.listOfflineTasks();
      setTasks(data);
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
  useEffect(()=>{
    window.dispatchEvent(new CustomEvent('workbench:assistant-context',{detail:{route:'/listing',
      data:selected?{task_id:selected.task_id,title:selected.product.title,validation:selected.validation.status,
        category:selected.platform_binding.category_name,platform_saved:selected.platform_saved,
        note:'已保存商品资料，不含尚未提交的表单改动；不是执行授权。'}:null}}));
    return()=>window.dispatchEvent(new CustomEvent('workbench:assistant-context',{detail:{route:'/listing',data:null}}));
  },[selected]);

  return (
    <div className="listing-live-workspace" data-od-id="listing-task-drafts" aria-label="真实上架任务">
      <div className="listing-live-overview"><div><ClipboardCheck size={22}/><span><strong>{tasks===null?'—':tasks.length}</strong> 资料任务</span></div><div><span><strong>{(tasks||[]).filter(t=>t.validation.status==='VALID').length}</strong> 校验通过</span></div><span className="pipeline-safety"><ShieldAlert size={15}/>仅写草稿，不发布</span></div>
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

      <div className="listing-task-columns"><aside className="listing-task-picker"><header><span>02 / 选择任务</span><h2>商品资料任务</h2></header>{(tasks||[]).map(task=><button key={task.task_id} className={`listing-task-card ${selectedId===task.task_id?'is-selected':''}`} aria-pressed={selectedId===task.task_id} aria-label={`选择任务 ${task.task_id}`} onClick={()=>setSelectedId(task.task_id)}><span className="listing-task-symbol"><ClipboardCheck size={20}/></span><div><strong>{task.product.title}</strong><span className={`listing-task-validation ${task.validation.status==='VALID'?'is-ready':'is-blocked'}`}>{task.validation.status==='VALID'?'资料就绪':'资料需补充'}</span><small>{task.platform_binding.category_name||'类目待核对'}</small><small>{task.platform_saved?'已保存过草稿':task.browser.run_count?`${task.browser.run_count} 次执行记录`:'尚未执行'} · {new Date(task.created_at).toLocaleDateString('zh-CN')}</small></div></button>)}{tasks&&!tasks.length&&<p className="listing-section-help">上传商品资料后，任务会显示在这里。</p>}</aside><div className="listing-task-editor">
      {selected ? (
        <>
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

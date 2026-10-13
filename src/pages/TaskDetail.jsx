import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, Check, ChevronRight, Clock3, ExternalLink,
  FileText, LoaderCircle, CirclePlay, Search, XCircle,
} from 'lucide-react';
import { EmptyState, ErrorState, Modal, PageHeader, SkeletonRows, StatusBadge } from '../components/UI';
import { statusMeta } from '../data/statusMeta';
import { apiClient } from '../services/apiClient';
import { useApp } from '../state/AppState';
import { taskDetailModel } from '../data/taskDetailModel';
import { ExportActions } from '../components/agent/ExportActions';

const runStatusMeta = {
  queued: { label: '排队中', tone: 'info' },
  running: { label: '执行中', tone: 'running' },
  completed: { label: '已完成', tone: 'success' },
  failed: { label: '失败', tone: 'danger' },
  interrupted: { label: '已中断', tone: 'neutral' },
};

const formatTime = (value) => (value ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : '—');

const taskName = (task) => task.title || task.skill_name || '未命名任务';

function summarize(value) {
  if (value == null) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (Array.isArray(value)) return value.map(summarize).filter(Boolean).join('；').slice(0, 300);
  if (typeof value === 'object') {
    if (typeof value.text === 'string' && value.text.trim()) return value.text;
    if (value.summary != null) return summarize(value.summary);
    if (value.result != null) return summarize(value.result);
    const ignored = new Set(['conversation_id', 'user_id', 'steps', 'entities', 'active_step_index', 'pending_confirmation', 'skill_payload', 'scenario']);
    return Object.entries(value)
      .filter(([key]) => !ignored.has(key))
      .map(([key, item]) => { const text = summarize(item); return text ? `${key}：${text}` : ''; })
      .filter(Boolean)
      .slice(0, 10)
      .join('\n')
      .slice(0, 600);
  }
  return '';
}

export default function TaskDetail() {
  const { toast } = useApp();
  const [tasks, setTasks] = useState([]);
  const [detail, setDetail] = useState(null);
  const [selectedId, setSelectedId] = useState(() => new URLSearchParams(window.location.hash.split('?')[1] || '').get('id'));
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [dataOpen, setDataOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);

  const loadTasks = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await apiClient.listTasks();
      const list = Array.isArray(rows) ? rows : [];
      setTasks(list);
      if (!selectedId && list.length) setSelectedId(list[0].id);
    } catch (loadError) {
      setError(loadError);
    } finally {
      setLoading(false);
    }
  }, [selectedId]);

  useEffect(() => { loadTasks(); }, []);

  // 阶段2页面保活：重新进入任务页时刷新列表与当前任务；任务页不再重挂载后，
  // 也要自己跟进 URL ?id= 的变化（其他页面带 id 跳转过来的场景）。
  const refreshRef = useRef(() => {});
  refreshRef.current = () => { loadTasks(); loadDetail(selectedId); };
  useEffect(() => {
    const onPageActive = (event) => { if (event.detail?.route === '/tasks') refreshRef.current(); };
    const onHash = () => {
      const nextId = new URLSearchParams(window.location.hash.split('?')[1] || '').get('id');
      if (nextId && nextId !== selectedId) setSelectedId(nextId);
    };
    window.addEventListener('workbench:page-active', onPageActive);
    window.addEventListener('hashchange', onHash);
    return () => {
      window.removeEventListener('workbench:page-active', onPageActive);
      window.removeEventListener('hashchange', onHash);
    };
  }, [selectedId, loadTasks, loadDetail]);

  const loadDetail = useCallback(async (id) => {
    if (!id) { setDetail(null); return; }
    setError(null);
    setDetailLoading(true);
    try {
      setDetail(await apiClient.getTask(id));
    } catch (loadError) {
      setError(loadError);
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedId) {
      loadDetail(selectedId);
      const url = new URL(window.location.href);
      const hash = `/tasks?id=${encodeURIComponent(selectedId)}`;
      if (window.location.hash !== `#${hash}`) history.replaceState(null, '', `#${hash}`);
    } else {
      setDetail(null);
    }
  }, [selectedId, loadDetail]);

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return tasks;
    return tasks.filter((task) => taskName(task).toLowerCase().includes(keyword) || task.id.toLowerCase().includes(keyword));
  }, [tasks, query]);

  const selectedTask = detail && detail.id === selectedId ? detail : tasks.find((task) => task.id === selectedId) || null;
  const meta = selectedTask ? statusMeta[selectedTask.status] : null;
  const view = taskDetailModel(selectedTask);
  const canResume = !detailLoading && !error && view.canResume;

  const runAction = async () => {
    if (!selectedTask) return;
    setSubmitting(true);
    try {
      await apiClient.resumeTask(selectedTask.id);
      toast('恢复请求已处理，请查看最新任务状态');
      await Promise.all([loadTasks(), loadDetail(selectedTask.id)]);
    } catch (actionError) {
      toast(actionError.status === 409 ? '任务状态已变化或当前不能恢复，请刷新后查看原会话与确认中心。' : actionError.message || '操作失败，请稍后重试');
      await Promise.all([loadTasks(), loadDetail(selectedTask.id)]);
    } finally {
      setSubmitting(false);
    }
  };

  const openAgent = () => {
    if (!selectedTask?.conversation_id) return;
    const url = new URL(window.location.href);
    history.replaceState(null, '', `#/agent?conversation=${encodeURIComponent(selectedTask.conversation_id)}`);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  };

  return (
    <div>
      <PageHeader eyebrow="真实任务记录" title="任务执行详情" description="查看提交资料、已保存的产出与执行记录，按任务当前状态补充信息、审核或恢复。" actions={<button className="secondary-button" disabled={submitting || detailLoading} onClick={() => Promise.all([loadTasks(), loadDetail(selectedId)])}>刷新状态</button>} />
      {error ? <ErrorState title="任务数据加载失败" description={error.message} onRetry={() => Promise.all([loadTasks(), loadDetail(selectedId)])} /> : null}
      <div className="task-detail-layout">
        <aside className="panel task-list-panel" data-od-id="task-list">
          <div className="search-box"><Search size={16} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索任务" /></div>
          <div className="task-selector-list">
            {loading ? <SkeletonRows count={5} columns={2} /> : filtered.map((task) => (
              <button key={task.id} className={selectedId === task.id ? 'selected' : ''} onClick={() => setSelectedId(task.id)}>
                <div><strong>{taskName(task)}</strong><small>{task.id}</small></div><StatusBadge status={task.status} compact />
              </button>
            ))}
            {!loading && !filtered.length ? <EmptyState title="没有匹配的任务" description={tasks.length ? '换个关键词再搜索' : '目前还没有任务，去 Agent 工作台发起一个吧。'} action={tasks.length ? null : <button className="primary-button" onClick={() => { window.location.hash = '/agent'; }}>进入 Agent 工作台</button>} /> : null}
          </div>
        </aside>

        <section className="task-detail-main">
          {!selectedTask && !loading ? (
            <div className="panel"><EmptyState title="选择一个任务" description="从左侧列表选择任务查看真实执行详情。" /></div>
          ) : null}
          {selectedTask ? (
            <>
              <div className="panel task-overview" data-od-id="task-overview">
                <div className="task-overview-heading">
                  <div>
                    <span>{selectedTask.id} · {selectedTask.skill_name || '业务任务'}</span>
                    <h2>{taskName(selectedTask)}</h2>
                    <div className="task-overview-meta">
                      <StatusBadge status={selectedTask.status} />
                      <span><Clock3 size={15} />创建于 {formatTime(selectedTask.created_at)}</span>
                      <span>更新于 {formatTime(selectedTask.updated_at)}</span>
                    </div>
                  </div>
                  <div className="task-control-group">
                    {canResume ? <button className="primary-button" disabled={submitting} onClick={runAction}><CirclePlay size={17} />{submitting ? '处理中…' : '恢复执行'}</button> : null}
                    {selectedTask.status === 'waiting_confirmation' ? <button className="primary-button" onClick={() => { window.location.hash = '/confirmations'; }}>前往确认中心<ChevronRight size={16} /></button> : null}
                    {selectedTask.conversation_id ? <button className="secondary-button" onClick={openAgent}><ExternalLink size={16} />在 Agent 会话中打开</button> : null}
                  </div>
                </div>
                <div className="task-message tone-panel">
                  <span className={`message-icon tone-${meta?.tone || 'neutral'}`}>
                    {selectedTask.status === 'running' ? <LoaderCircle className="spin" size={20} /> : selectedTask.status === 'completed' ? <Check size={20} /> : <AlertTriangle size={20} />}
                  </span>
                  <div><strong>{meta?.label || selectedTask.status}</strong><p>{view.hint}</p>{view.missing.length ? <p>待补充：{view.missing.join('、')}</p> : null}</div>
                </div>
              </div>

              <div className="task-bottom-grid">
                <section className="panel timeline-panel">
                  <div className="panel-heading"><div><span>执行记录</span><h2>运行轨迹</h2></div></div>
                  {detailLoading ? <SkeletonRows count={3} columns={3} /> : (selectedTask.runs || []).length ? (
                    <ol className="run-timeline">
                      {(selectedTask.runs || []).map((run) => {
                        const runMeta = runStatusMeta[run.status] || { label: run.status, tone: 'neutral' };
                        return (
                          <li key={run.id}>
                            <span className={`run-dot tone-${runMeta.tone}`}>{run.status === 'completed' ? <Check size={14} /> : run.status === 'running' ? <LoaderCircle className="spin" size={14} /> : run.status === 'failed' ? <XCircle size={14} /> : <Clock3 size={13} />}</span>
                            <div><strong>第 {run.attempt} 次运行 · {runMeta.label}</strong><p>{run.started_at ? `开始于 ${formatTime(run.started_at)}` : '尚未开始'}{run.finished_at ? ` · 结束于 ${formatTime(run.finished_at)}` : ''}</p>{run.error ? <em>失败原因：{JSON.stringify(run.error).slice(0, 200)}</em> : null}</div>
                          </li>
                        );
                      })}
                    </ol>
                  ) : <EmptyState title="暂无运行记录" description="任务尚未开始执行，或执行上下文已清理。" />}
                </section>

                <section className="panel live-log">
                  <div className="panel-heading"><div><span>任务数据</span><h2>业务结果</h2></div><button className="text-button" onClick={() => setDataOpen(true)}><FileText size={15} />结构化数据</button></div>
                  {selectedTask.error ? <div className="resolved-banner rejected"><AlertTriangle size={16} />执行出错：{JSON.stringify(selectedTask.error).slice(0, 400)}</div> : null}
                  <div className="confirmation-payload"><span>任务输入 · 提交资料与执行上下文</span><pre>{summarize(selectedTask.input) || '暂无输入记录'}</pre></div>
                  <div className="confirmation-payload"><span>已保存的任务产出 · 模型或业务步骤生成</span><pre>{view.internal ? '意图识别不产生业务交付文件。' : summarize(selectedTask.output) || '尚未保存最终输出；输入资料不代表执行结果。'}</pre></div>
                  <p>来源说明：输入包含提交资料及处理上下文；产出来自任务执行，事实与规格仍需核对。当前页面未逐字段核实来源，也不代表已读取真实 1688 店铺数据。</p>
                  {view.canExport && !detailLoading && !error ? <ExportActions key={selectedTask.id} conversationId={selectedTask.conversation_id} taskId={selectedTask.id} /> : null}
                  <p>结果记录保存在当前服务中，可从本任务或原会话回看。点击下载文本、表格或 JSON 时，会同时归档到资料库，并保存一份到浏览器指定位置（通常为“下载”文件夹）。</p>
                  <p>上传文件与已保存的生成图片可到<a href="#/files">文件中心</a>查看；图片版本与审核状态请回到原会话查看。</p>
                </section>
              </div>
            </>
          ) : null}
        </section>
      </div>

      <Modal open={dataOpen} onClose={() => setDataOpen(false)} title="任务结构化数据" description={selectedTask ? `${selectedTask.id} · ${taskName(selectedTask)}` : ''} id="task-data-dialog" footer={<button className="primary-button" onClick={() => setDataOpen(false)}>关闭</button>}>
        {selectedTask ? <div className="approval-detail"><div className="confirmation-payload"><span>输入 input</span><pre>{JSON.stringify(selectedTask.input ?? null, null, 2)}</pre></div><div className="confirmation-payload"><span>输出 output</span><pre>{JSON.stringify(selectedTask.output ?? null, null, 2)}</pre></div></div> : null}
      </Modal>
    </div>
  );
}

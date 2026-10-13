import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowRight, CalendarDays, ClipboardList, FileSpreadsheet,
  Bot, Images, MessageSquareText, PackageSearch, Plus, Search, ShieldCheck, Sparkles, Store,
} from 'lucide-react';
import { useApp } from '../state/AppState';
import { EmptyState, ErrorState, PageHeader, SkeletonRows, StatusBadge } from '../components/UI';
import { apiClient } from '../services/apiClient';
import { buildDashboardModel } from '../data/dashboardModel';

const quickActionIcons = {
  file: FileSpreadsheet,
  listing: Sparkles,
  message: MessageSquareText,
  store: Store,
  search: Search,
  supplier: PackageSearch,
  clipboard: ClipboardList,
  image: Images,
};

export default function Dashboard({ sessionUser }) {
  const { scene, profile } = useApp();
  const activeProfile = sessionUser?.display_name ? { ...profile, displayName: sessionUser.display_name } : profile;
  const [loading, setLoading] = useState(true);
  const [dataError, setDataError] = useState(null);
  const [serverTasks, setServerTasks] = useState([]);
  const [pendingConfirmations, setPendingConfirmations] = useState([]);
  const [now, setNow] = useState(() => new Date());

  const load = async () => {
    setLoading(true);
    setDataError(null);
    try {
      const [taskRows, confirmationRows] = await Promise.all([
        apiClient.listTasks(),
        apiClient.listConfirmations('pending'),
      ]);
      setServerTasks(Array.isArray(taskRows) ? taskRows : []);
      setPendingConfirmations(Array.isArray(confirmationRows) ? confirmationRows : []);
    } catch (error) {
      setDataError(error);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    const clockTimer = window.setInterval(() => setNow(new Date()), 60_000);
    // 阶段2页面保活：重新进入看板时刷新，避免保活导致旧数据。
    const onPageActive = (event) => { if (event.detail?.route === '/dashboard') load(); };
    window.addEventListener('workbench:page-active', onPageActive);
    return () => {
      window.clearInterval(clockTimer);
      window.removeEventListener('workbench:page-active', onPageActive);
    };
  }, []);

  const dashboard = useMemo(
    () => buildDashboardModel({
      tasks: serverTasks,
      confirmations: pendingConfirmations,
      scene,
      profile: activeProfile,
      now,
    }),
    [serverTasks, pendingConfirmations, scene, activeProfile, now],
  );
  const navigate = (path) => { window.location.hash = path; };

  return (
    <div className="dashboard-page">
      <PageHeader
        eyebrow={<><span className="date-chip">{dashboard.dateLabel}</span> {loading ? '正在加载任务' : dataError ? '任务数据暂不可用' : `当前有 ${dashboard.attention} 个任务需要关注`}</>}
        title={dashboard.greeting}
        description={dashboard.description}
        actions={<><span className="date-select"><CalendarDays size={16} />全部时间 · 全部场景</span><button type="button" className="primary-button" onClick={() => navigate('/create')}><Plus size={16} />创建任务</button></>}
      />

      <section className="panel agent-entry-card" data-od-id="agent-entry-card">
        <div className="agent-entry-icon"><Bot size={24} /></div>
        <div className="agent-entry-copy">
          <span>1688 专项 Agent</span>
          <h2>一句话启动完整业务流程</h2>
          <p>整理商品资料、比较供应商、规划素材或发起业务任务；需要人工确认时会自动暂停。</p>
        </div>
        <div className="agent-entry-capabilities"><span>语音输入</span><span>模块执行</span><span>人工确认</span></div>
        <button type="button" className="primary-button" onClick={() => navigate('/agent')}>进入 Agent 工作台<ArrowRight size={17} /></button>
      </section>

      {dataError ? <ErrorState title="看板数据加载失败" description={dataError.message} onRetry={load} /> : null}

      <section className="hero-operations" data-od-id="dashboard-overview-card" aria-busy={loading}>
        <div className="hero-grid" aria-hidden="true" />
        <div className="hero-main">
          <p className="hero-kicker">{dashboard.monthLabel}</p>
          <span>当前账号真实业务任务</span>
          <strong>{loading || dataError ? '—' : dashboard.total.toLocaleString('en-US')}<small> 个任务</small></strong>
          <div className="hero-growth">{loading ? '正在读取任务记录…' : dataError ? '暂无法获取统计，请重新加载' : dashboard.growth}</div>
        </div>
        <div className="hero-chart" aria-label="任务完成率">
          <div className="chart-caption"><span>任务完成率</span><b>{loading || dataError || !dashboard.total ? '—' : `${dashboard.completionRate}%`}</b></div>
          <p>{loading ? '正在加载…' : dataError ? '统计暂不可用' : dashboard.total ? `${dashboard.completed} 个已完成 / ${dashboard.total} 个业务任务` : '还没有业务任务，从 Agent 发起第一项任务后查看进度。'}</p>
          {!loading && !dataError && dashboard.total > 0 ? <progress className="dashboard-completion-progress" aria-label="真实任务完成率" value={dashboard.completed} max={dashboard.total} /> : null}
          <div className="chart-axis"><span>来源：当前账号任务记录</span><span>不含普通聊天识别记录</span></div>
        </div>
        <div className="hero-stats">
          <div><span className="metric-dot green" />已完成<strong>{loading || dataError ? '—' : dashboard.completed}</strong><small>任务</small></div>
          <div><span className="metric-dot amber" />待人工确认<strong>{loading || dataError ? '—' : dashboard.pending}</strong><small>项</small></div>
          <div><span className="metric-dot blue" />执行中<strong>{loading || dataError ? '—' : dashboard.running}</strong><small>任务</small></div>
        </div>
      </section>

      <section className="quick-section" data-od-id="quick-actions">
        <div className="section-heading"><div><span>快捷入口</span><h2>现在要处理什么？</h2></div></div>
        <div className="quick-actions-grid">
          {dashboard.quickActions.map((item) => { const Icon = quickActionIcons[item.icon]; return <button className="quick-action" key={item.label} onClick={() => navigate(item.path)} data-od-id={`quick-${item.icon}`}><span><Icon size={21} /></span><div><strong>{item.label}</strong><small>{item.detail}</small></div><ArrowRight size={17} /></button>; })}
        </div>
      </section>

      <div className="dashboard-lower">
        <section className="panel recent-panel" data-od-id="recent-tasks-card">
          <div className="panel-heading"><div><span>最近任务</span><h2>业务正在推进</h2></div><button className="text-button" onClick={() => navigate('/tasks')}>查看全部<ArrowRight size={15} /></button></div>
          {loading ? <SkeletonRows count={4} columns={5} /> : dataError ? <p>任务列表暂不可用，请使用上方“重新加载”。</p> : dashboard.recentTasks.length ? <div className="compact-task-list">
            {dashboard.recentTasks.map((task) => <button key={task.id} onClick={() => navigate(`/tasks?id=${task.id}`)} className="compact-task"><span className="task-icon"><Bot size={18} /></span><div><strong>{task.name}</strong><small>{task.id} · {task.updated}</small></div><StatusBadge status={task.status} compact /></button>)}
          </div> : <EmptyState title="开始你的第一项业务任务" description="准备一份商品资料，在 Agent 中输入“帮我整理这款商品的资料”。按提示补充信息，完成后在任务详情查看结果。" action={<button className="primary-button" onClick={() => navigate('/agent')}>向 Agent 描述需求</button>} />}
        </section>

        <section className="panel safety-panel" data-od-id="safety-card">
          <div className="panel-heading"><div><span>人工确认</span><h2>查看需要你决定的事项</h2></div></div>
          <div className="approval-ring"><div className="ring"><strong>{loading || dataError ? '—' : dashboard.pending}</strong><span>待处理</span></div><div><b>由你决定是否执行</b><p>在确认中心查看待批准的任务。1688 店铺连接与外部发布仍待接入。</p></div></div>
          <button className="secondary-button full" onClick={() => navigate('/confirmations')}><ShieldCheck size={17} />进入确认中心</button>
        </section>
      </div>
    </div>
  );
}

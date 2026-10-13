import React, { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, Clock3, Eye, Search, ShieldAlert, XCircle } from 'lucide-react';
import { EmptyState, ErrorState, Modal, PageHeader, RiskNotice, SkeletonRows, Tabs } from '../components/UI';
import { apiClient } from '../services/apiClient';
import { useApp } from '../state/AppState';
import { fieldLabelsJoin } from '../utils/fieldLabels';

const createKey = () => globalThis.crypto?.randomUUID?.() || `confirm-${Date.now()}-${Math.random()}`;
const formatTime = (value) => value ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : '—';

export default function Confirmations() {
  const { toast } = useApp();
  const [confirmations, setConfirmations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState('pending');
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(null);
  const [decision, setDecision] = useState('approve');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState('');
  const [handoff, setHandoff] = useState(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await apiClient.listConfirmations();
      if (!Array.isArray(rows)) throw new Error('后端未返回确认列表');
      setConfirmations(rows);
    } catch (nextError) {
      setError(nextError);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); }, []);
  // 阶段2页面保活：重新进入确认中心时刷新，避免保活导致旧确认单列表。
  useEffect(() => {
    const onPageActive = (event) => { if (event.detail?.route === '/confirmations') load(); };
    window.addEventListener('workbench:page-active', onPageActive);
    return () => window.removeEventListener('workbench:page-active', onPageActive);
  }, []);

  const counts = useMemo(() => ({
    pending: confirmations.filter((item) => item.status === 'pending').length,
    approved: confirmations.filter((item) => item.status === 'approved').length,
    rejected: confirmations.filter((item) => item.status === 'rejected').length,
  }), [confirmations]);
  const rows = confirmations.filter((item) => item.status === tab && (!query || `${item.summary}${item.task_id}${item.action_type}`.includes(query)));
  const open = (item, nextDecision) => {
    setActive(item);
    setDecision(nextDecision);
    setReason('');
    setIdempotencyKey(createKey());
  };
  const submit = async () => {
    if (!active || submitting) return;
    setSubmitting(true);
    try {
      const payload = { version: active.version, idempotency_key: idempotencyKey };
      if (decision === 'approve') await apiClient.approveConfirmation(active.id, payload);
      else await apiClient.rejectConfirmation(active.id, { ...payload, reason });
      toast(decision === 'approve' ? '已明确批准，任务进入后续队列' : '已拒绝，未产生外部影响', decision === 'approve' ? 'success' : 'warning');
      setActive(null);
      // 批准后把人送回上架工作台继续下一步 —— 交接显式化，不让用户自己想回哪。
      if (decision === 'approve') setHandoff({ taskId: active.task_id });
      await load();
    } catch (nextError) {
      setError(nextError);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <PageHeader eyebrow="安全边界" title="人工确认中心" description="所有会修改店铺、联系外部对象、创建单据或产生费用的动作，都在这里明确影响后再决定。" />
      {handoff ? (
        <div className="resolved-banner approved" style={{ marginBottom: 12 }} data-od-id="approval-handoff">
          已批准任务 <code>{handoff.taskId}</code> 的执行申请 ——{' '}
          <a href="#/listing">回到商品上架工作台继续</a>。批准已记录，确认中心和对话里的批准写的是同一张确认单。
          <button className="secondary-button" style={{ marginLeft: 12 }} onClick={() => setHandoff(null)}>知道了</button>
        </div>
      ) : null}
      {error ? <ErrorState title="确认数据加载失败" description={error.message} onRetry={load} /> : null}
      <div className="confirmation-stats"><div className="panel"><Clock3 size={20} /><span>等待确认</span><strong>{counts.pending}</strong></div><div className="panel"><CheckCircle2 size={20} /><span>已批准</span><strong>{counts.approved}</strong></div><div className="panel"><XCircle size={20} /><span>已拒绝</span><strong>{counts.rejected}</strong></div></div>
      <section className="panel confirmation-panel" data-od-id="confirmation-center">
        <div className="list-toolbar"><Tabs tabs={[{ value: 'pending', label: '等待确认', count: counts.pending }, { value: 'approved', label: '已批准', count: counts.approved }, { value: 'rejected', label: '已拒绝', count: counts.rejected }]} value={tab} onChange={setTab} id="confirmation-tabs" /><div className="search-box"><Search size={16} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索任务或动作" /></div></div>
        {loading ? <SkeletonRows count={4} columns={4} /> : rows.length ? <div className="confirmation-list">{rows.map((item) => <article key={item.id} data-od-id={`confirmation-${item.id.toLowerCase()}`}><span className={`confirmation-icon ${item.status}`}><ShieldAlert size={20} /></span><div className="confirmation-copy"><div><span>{item.action_type}</span><small>{formatTime(item.created_at)}</small></div><h3>{item.summary}</h3><p>{JSON.stringify(item.payload)}</p><footer><span>{item.task_id}</span><em>{item.risk_level} 风险</em><em>版本 {item.version}</em></footer></div><div className="confirmation-actions">{item.status === 'pending' ? <><button className="secondary-button" onClick={() => open(item, 'reject')}>拒绝</button><button className="primary-button" onClick={() => open(item, 'approve')}>查看并确认</button></> : <button className="secondary-button" onClick={() => open(item, item.status === 'approved' ? 'approve' : 'reject')}><Eye size={16} />查看记录</button>}</div></article>)}</div> : <EmptyState title="当前筛选下没有确认事项" description="新的高风险动作会自动进入这里。" />}
      </section>

      <Modal open={Boolean(active)} onClose={() => setActive(null)} title={decision === 'approve' ? '批准外部业务操作' : '拒绝外部业务操作'} description={active ? `${active.id} · ${active.task_id}` : ''} id="approval-dialog" footer={active?.status === 'pending' ? <><button className="secondary-button" onClick={() => setActive(null)}>返回检查</button><button className={decision === 'approve' ? 'primary-button' : 'danger-button'} disabled={submitting || (decision === 'reject' && !reason.trim()) || (decision === 'approve' && active.missing_fields?.length)} onClick={submit}>{submitting ? '处理中…' : decision === 'approve' ? '明确批准并继续' : '确认拒绝'}</button></> : <button className="primary-button" onClick={() => setActive(null)}>关闭</button>}>
        {active ? <div className="approval-detail"><RiskNotice title="确认后的具体影响">{active.summary}</RiskNotice><dl><div><dt>动作类型</dt><dd>{active.action_type}</dd></div><div><dt>风险级别</dt><dd>{active.risk_level}</dd></div><div><dt>关联任务</dt><dd>{active.task_id}</dd></div><div><dt>确认版本</dt><dd>{active.version}</dd></div></dl><div className="confirmation-payload"><span>实际执行参数</span><pre>{JSON.stringify(active.payload, null, 2)}</pre></div>{active.missing_fields?.length ? <div className="resolved-banner rejected">仍缺少：{fieldLabelsJoin(active.missing_fields)}。请先回到 Agent 对话补充信息，系统会生成新版本。</div> : null}{active.status === 'pending' && decision === 'reject' ? <label className="field"><span>拒绝原因 <em>必填</em></span><textarea rows="3" value={reason} onChange={(event) => setReason(event.target.value)} placeholder="说明需要修改的内容，Agent 将保留现场并停止外部操作。" /></label> : active.status !== 'pending' ? <div className={`resolved-banner ${active.status}`}>{active.status === 'approved' ? '此操作已批准并记录。' : '此操作已拒绝，未产生外部影响。'}</div> : null}</div> : null}
      </Modal>
    </div>
  );
}

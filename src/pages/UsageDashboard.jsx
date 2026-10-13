import React, { useEffect, useMemo, useState } from 'react';
import { Activity, BarChart3, Clock3, Coins, Image, LoaderCircle, RefreshCw, TriangleAlert } from 'lucide-react';
import { ErrorState, PageHeader, SkeletonRows } from '../components/UI';
import { apiClient } from '../services/apiClient';
import { buildUsageView, formatUsd } from '../data/usageModel';

const isoDay = (date) => {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
};
const initialRange = () => {
  const end = new Date();
  end.setDate(end.getDate() + 1);
  const start = new Date();
  start.setDate(start.getDate() - 29);
  return { start: isoDay(start), end: isoDay(end) };
};

const groupLabels = { model: '模型', skill: 'Skill', task: '任务', day: '日期' };

export default function UsageDashboard() {
  const [range, setRange] = useState(initialRange);
  const [groupBy, setGroupBy] = useState('model');
  const [summary, setSummary] = useState(null);
  const [reconciliations, setReconciliations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [reconciling, setReconciling] = useState(false);
  const [error, setError] = useState(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [nextSummary, history] = await Promise.all([
        apiClient.getUsageSummary({ ...range, groupBy }),
        apiClient.listUsageReconciliations(),
      ]);
      setSummary(nextSummary);
      setReconciliations(Array.isArray(history) ? history : []);
    } catch (nextError) {
      setError(nextError);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, [range.start, range.end, groupBy]);
  const latest = reconciliations[0] || null;
  const view = useMemo(() => buildUsageView(summary, latest), [summary, latest]);

  const reconcile = async () => {
    setReconciling(true);
    setError(null);
    try {
      const result = await apiClient.reconcileUsage(range);
      if (result.status === 'unavailable') {
        setError(new Error('未配置 OPENAI_ADMIN_KEY，暂时只能查看本地记录与估算。'));
      }
      await load();
    } catch (nextError) {
      setError(nextError);
    } finally {
      setReconciling(false);
    }
  };

  return (
    <div>
      <PageHeader eyebrow="试用观测" title="模型与 Image 2 用量分析" description="分别查看本地调用记录、价格快照估算和 OpenAI 官方 Costs 对账；估算不是发票金额。" actions={<button className="primary-button" onClick={reconcile} disabled={reconciling}>{reconciling ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />}{reconciling ? '正在对账…' : '官方用量对账'}</button>} />
      {error ? <ErrorState title="用量数据暂时不完整" description={error.message} onRetry={load} /> : null}

      <section className="usage-filters panel">
        <label><span>开始日期</span><input type="date" value={range.start} onChange={(event) => setRange((current) => ({ ...current, start: event.target.value }))} /></label>
        <label><span>结束日期（不含）</span><input type="date" value={range.end} onChange={(event) => setRange((current) => ({ ...current, end: event.target.value }))} /></label>
        <label><span>明细维度</span><select value={groupBy} onChange={(event) => setGroupBy(event.target.value)}><option value="model">按模型</option><option value="skill">按 Skill</option><option value="task">按任务</option><option value="day">按日期</option></select></label>
      </section>

      <section className="usage-kpis">
        <article className="panel"><Activity size={20} /><span>总调用</span><strong>{view.totalCalls.toLocaleString()}</strong><small>文本与图片合计</small></article>
        <article className="panel"><BarChart3 size={20} /><span>文本 tokens</span><strong>{view.totalTokens.toLocaleString()}</strong><small>Luna / Terra / Sol</small></article>
        <article className="panel"><Image size={20} /><span>生成图片</span><strong>{view.generatedImages}</strong><small>Image 2 成功结果</small></article>
        <article className="panel"><TriangleAlert size={20} /><span>失败率</span><strong>{view.failureRate}</strong><small>失败调用占比</small></article>
        <article className="panel"><Clock3 size={20} /><span>中位耗时</span><strong>{view.medianLatency.toLocaleString()}</strong><small>毫秒</small></article>
      </section>

      <section className="usage-cost-grid">
        <article className="panel usage-cost-card"><header><div><Coins size={18} /><span>本地估算</span></div><em>非发票</em></header><strong>{view.localEstimate}</strong><p>仅在已配置对应日期价格快照时计算；未配置的模型不会被虚构价格。</p></article>
        <article className="panel usage-cost-card official"><header><div><RefreshCw size={18} /><span>官方 Costs</span></div><em className={view.reconciliationStatus}>{view.reconciliationStatus === 'matched' ? '已匹配' : view.reconciliationStatus === 'warning' ? '有差异' : '未对账'}</em></header><strong>{view.officialCost}</strong><p>以 OpenAI 组织 Costs API 为准；财务核对仍以账单系统为最终依据。</p></article>
      </section>

      <section className="panel usage-table-panel">
        <header><div><span>用量拆分</span><h2>按{groupLabels[groupBy]}统计</h2></div><small>{range.start} 至 {range.end}</small></header>
        {loading ? <SkeletonRows count={5} columns={6} /> : <div className="table-scroll"><table><thead><tr><th>{groupLabels[groupBy]}</th><th>调用</th><th>失败</th><th>文本 tokens</th><th>图片</th><th>本地估算</th></tr></thead><tbody>{view.groups.length ? view.groups.map((row) => <tr key={row.key}><td><strong>{row.key}</strong></td><td>{row.call_count}</td><td>{row.failed_calls}</td><td>{row.text_tokens.toLocaleString()}</td><td>{row.images}</td><td>{formatUsd(row.estimated_cost)}</td></tr>) : <tr><td colSpan="6" className="usage-empty-row">所选时间段还没有真实调用记录</td></tr>}</tbody></table></div>}
        <footer><span>本地估算与官方 Costs 分栏展示，不会合并冒充实际账单。</span></footer>
      </section>
    </div>
  );
}

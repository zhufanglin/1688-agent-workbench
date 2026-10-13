import React, { useEffect, useState } from 'react';
import { Download, Search, ShieldCheck } from 'lucide-react';
import { EmptyState, ErrorState, PageHeader, Pagination, SkeletonRows } from '../components/UI';
import { apiClient } from '../services/apiClient';

const actionLabel = (value) => ({
  'session.login': '登录内部工作台',
  'session.logout': '退出内部工作台',
  'confirmation.approved': '批准人工确认',
  'confirmation.rejected': '拒绝人工确认',
  'image.accepted': '采用图片版本',
  'image.rejected': '放弃图片版本',
}[value] || value);

export default function AuditLog() {
  const [query, setQuery] = useState('');
  const [targetType, setTargetType] = useState('');
  const [page, setPage] = useState(1);
  const [result, setResult] = useState({ items: [], total: 0, page_size: 25 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      setResult(await apiClient.listAuditLogs({ action: query.trim(), targetType, page, pageSize: 25 }));
    } catch (nextError) {
      setError(nextError);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { const timer = window.setTimeout(load, 200); return () => window.clearTimeout(timer); }, [query, targetType, page]);

  const exportRows = () => {
    const blob = new Blob([JSON.stringify(result.items, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `agent-audit-${new Date().toISOString().slice(0, 10)}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  };
  const pages = Math.max(1, Math.ceil((result.total || 0) / (result.page_size || 25)));

  return (
    <div>
      <PageHeader eyebrow="合规与追踪" title="操作记录和审计日志" description="审计记录由后端追加保存，覆盖内部登录、人工确认与图片版本审阅。" actions={<button className="secondary-button" onClick={exportRows} disabled={!result.items.length}><Download size={17} />导出当前页</button>} />
      {error ? <ErrorState title="审计日志加载失败" description={error.message} onRetry={load} /> : null}
      <section className="panel audit-notice"><ShieldCheck size={21} /><div><strong>审计日志不可由前端用户修改</strong><span>页面只读取后端 SQLite 的追加记录，不再使用 LocalStorage 演示数据。</span></div></section>
      <section className="panel data-panel" data-od-id="audit-log-table">
        <div className="table-toolbar"><div className="search-box"><Search size={17} /><input value={query} onChange={(event) => { setQuery(event.target.value); setPage(1); }} placeholder="搜索动作，例如 image 或 session" /></div><select value={targetType} onChange={(event) => { setTargetType(event.target.value); setPage(1); }}><option value="">全部目标类型</option><option value="session">会话</option><option value="confirmation">人工确认</option><option value="image_call">图片版本</option></select></div>
        {loading ? <SkeletonRows count={6} columns={6} /> : <div className="table-scroll"><table><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>目标类型</th><th>目标</th><th>详情</th></tr></thead><tbody>{result.items.map((log) => <tr key={log.id}><td><time>{new Date(log.created_at).toLocaleString('zh-CN')}</time></td><td>{log.actor_id}</td><td><strong>{actionLabel(log.action)}</strong></td><td><span className="plain-tag tag-info">{log.target_type}</span></td><td><span className="mono-text">{log.target_id}</span></td><td>{Object.keys(log.details || {}).length ? JSON.stringify(log.details) : '—'}</td></tr>)}</tbody></table></div>}
        {!loading && !result.items.length ? <EmptyState title="没有匹配的审计记录" description="执行登录、确认或图片审阅后会自动写入。" /> : <div className="table-footer"><span>共 {result.total || 0} 条后端记录</span><Pagination page={page} pages={pages} onChange={setPage} /></div>}
      </section>
    </div>
  );
}

import React from 'react';
import { AlertTriangle, Inbox } from 'lucide-react';

export function SkeletonRows({ count = 5, columns = 5 }) {
  return <div className="skeleton-list" aria-label="正在加载">{Array.from({ length: count }).map((_, row) => <div className="skeleton-row" key={row}>{Array.from({ length: columns }).map((__, col) => <span key={col} style={{ width: `${Math.max(44, 92 - col * 8)}%` }} />)}</div>)}</div>;
}

export function EmptyState({ title = '暂无数据', description = '调整筛选条件后再试试', action }) {
  return <div className="empty-state" data-od-id="empty-state"><span className="empty-icon"><Inbox size={26} /></span><h3>{title}</h3><p>{description}</p>{action}</div>;
}

export function ErrorState({ title = '数据加载失败', description = '页面主体仍可使用，请稍后重试。', onRetry }) {
  return <div className="error-state" data-od-id="error-state"><AlertTriangle size={24} /><div><h3>{title}</h3><p>{description}</p></div>{onRetry ? <button className="secondary-button" onClick={onRetry}>重新加载</button> : null}</div>;
}

export function RiskNotice({ title = '需要人工确认', children }) {
  return <div className="risk-notice"><span><AlertTriangle size={19} /></span><div><strong>{title}</strong><p>{children}</p></div></div>;
}

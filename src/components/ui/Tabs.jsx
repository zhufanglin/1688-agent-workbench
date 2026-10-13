import React from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

export function Tabs({ tabs, value, onChange, id = 'tabs' }) {
  return <div className="tabs" role="tablist" data-od-id={id}>{tabs.map((tab) => <button key={tab.value} role="tab" aria-selected={value === tab.value} className={value === tab.value ? 'active' : ''} onClick={() => onChange(tab.value)}>{tab.label}{tab.count !== undefined ? <span>{tab.count}</span> : null}</button>)}</div>;
}

export function Pagination({ page, pages, onChange }) {
  if (pages <= 1) return null;
  return <div className="pagination" data-od-id="table-pagination"><button className="icon-button" disabled={page === 1} onClick={() => onChange(page - 1)} aria-label="上一页"><ChevronLeft size={18} /></button><span>第 {page} / {pages} 页</span><button className="icon-button" disabled={page === pages} onClick={() => onChange(page + 1)} aria-label="下一页"><ChevronRight size={18} /></button></div>;
}

import React from 'react';
import { statusMeta } from '../../data/statusMeta';

export function StatusBadge({ status, compact = false }) {
  const meta = statusMeta[status] || { label: status, tone: 'neutral' };
  return <span className={`status-badge tone-${meta.tone} ${compact ? 'compact' : ''}`} data-status={status}><i />{meta.label}</span>;
}

import React from 'react';
import { ShieldAlert } from 'lucide-react';
import { fieldLabelsJoin } from '../../utils/fieldLabels';

export function ConfirmationCard({ confirmation, busy = false, onApprove, onModify, onReject }) {
  const needsInformation = confirmation.action_type === 'provide_information' || confirmation.missing_fields?.length;
  const missingText = confirmation.missing_fields?.length ? fieldLabelsJoin(confirmation.missing_fields) : '';
  return (
    <aside className="agent-confirmation-card" data-agent-live-confirmation="true">
      <ShieldAlert size={18} />
      <div>
        <strong>{needsInformation ? '需要补充信息' : '等待人工确认'}</strong>
        <p>{confirmation.summary}</p>
        {confirmation.image_request && <p className="agent-image-size-summary">本次生成 {confirmation.image_request.count} 张 · {confirmation.image_request.slot_key} · {confirmation.image_request.size} 像素</p>}
        <small>{confirmation.action_type} · 版本 {confirmation.version}</small>
        {missingText ? <p className="agent-confirmation-missing">待补充：{missingText}</p> : null}
      </div>
      <div>
        <button type="button" className="secondary-button compact" disabled={busy} onClick={onModify}>修改信息</button>
        <button type="button" className="secondary-button compact" disabled={busy} onClick={onReject}>拒绝</button>
        {needsInformation ? (
          <span className="agent-confirmation-hint">请直接在对话中补充所需信息</span>
        ) : (
          <button type="button" className="primary-button compact agent-confirmation-approve" disabled={busy} onClick={onApprove}>批准并继续</button>
        )}
      </div>
    </aside>
  );
}

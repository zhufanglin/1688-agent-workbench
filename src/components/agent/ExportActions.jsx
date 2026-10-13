import React, {useState} from 'react';
import {apiClient} from '../../services/apiClient';

export function ExportActions({conversationId, taskId}) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const download = async (format) => {
    setBusy(true); setNotice('');
    try {
      const response = await fetch(apiClient.getAgentExportUrl(conversationId, taskId, format), {method:'POST', credentials:'same-origin'});
      if (!response.ok) throw new Error('archive_failed');
      const blob = await response.blob();
      if (!blob.size) throw new Error('empty_export');
      const encodedName = response.headers.get('content-disposition')?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
      const name = encodedName ? decodeURIComponent(encodedName) : `任务结果.${format}`;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url; anchor.download = name; document.body.appendChild(anchor);
      anchor.click(); anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice('已归档到资料库，并开始下载。');
    } catch {
      setNotice('归档失败，请重试或在资料库核对。');
    } finally {setBusy(false);}
  };
  return <div className="agent-export-actions">
    {[['md','文本'],['csv','表格'],['json','JSON']].map(([format,label]) => <button type="button" className="agent-export-chip" key={format} disabled={busy} onClick={()=>download(format)}>下载{label}</button>)}
    <small role="status">{busy ? '正在归档…' : notice || '导出时同时保存到资料库'}</small>
  </div>;
}

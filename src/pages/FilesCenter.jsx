import React, { useCallback, useEffect, useState } from 'react';
import {
  Download, FileArchive, FileQuestion, FileSpreadsheet, FileText,
  Image as ImageIcon, Search, Trash2, Video,
} from 'lucide-react';
import { EmptyState, ErrorState, Modal, PageHeader, Pagination, SkeletonRows, useSortedRows } from '../components/UI';
import { apiClient } from '../services/apiClient';
import { useApp } from '../state/AppState';
import './file-gallery.css';

function FilePreview({ file, onOpen }) {
  const [failed, setFailed] = useState(false);
  const Icon = typeIconMap[file.type] || FileQuestion;
  if (file.type !== '图片' || !file.available || failed) return <div className="file-gallery-preview file-gallery-placeholder"><Icon size={38} /><span>{!file.available ? '文件不可用' : failed ? '图片加载失败，可尝试下载原图' : file.type}</span></div>;
  return <button className="file-gallery-preview" aria-label={`查看原图 ${file.name}`} onClick={() => onOpen(file)}><img src={`/api/files/${encodeURIComponent(file.id)}/content`} alt={file.name} loading="lazy" decoding="async" onError={() => setFailed(true)} /></button>;
}

const typeIconMap = {
  Excel: FileSpreadsheet,
  CSV: FileSpreadsheet,
  PDF: FileText,
  压缩包: FileArchive,
  图片: ImageIcon,
  视频: Video,
};

function kindOf(file) {
  const extension = (file.original_name?.split('.').pop() || '').toLowerCase();
  if (['xlsx', 'xls'].includes(extension)) return 'Excel';
  if (extension === 'csv') return 'CSV';
  if (extension === 'pdf') return 'PDF';
  if (['zip', 'rar', '7z'].includes(extension)) return '压缩包';
  const mime = file.mime_type || '';
  if (mime.startsWith('image/')) return '图片';
  if (mime.startsWith('video/')) return '视频';
  return '文件';
}

const sizeText = (bytes) => {
  if (bytes == null) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`;
};

const timeText = (value) => (value ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value)) : '—');

export default function FilesCenter({ onOpenConversation, conversationId } = {}) {
  const { toast } = useApp();
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [preview, setPreview] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await apiClient.listFiles();
      setRows((Array.isArray(list) ? list : []).filter(file => file.origin_kind === 'generated_image' && kindOf(file) === '图片' && (conversationId === undefined || (file.source_conversations || []).some(source => source.id === conversationId))).map((file) => ({
        id: file.id,
        name: file.original_name,
        sources: file.source_conversations || [],
        tasks: file.source_tasks || [],
        versions: file.image_versions || [],
        origin: file.origin_kind,
        available: file.file_available !== false,
        mime_type: file.mime_type,
        type: kindOf(file),
        size: file.size_bytes,
        sizeText: sizeText(file.size_bytes),
        created_at: file.created_at,
        uploadedAt: timeText(file.created_at),
      })));
    } catch (loadError) {
      setError(loadError);
    } finally {
      setLoading(false);
    }
  }, [conversationId]);

  useEffect(() => { load(); }, [load]);

  // 阶段2页面保活：重新进入素材库时刷新，避免保活导致旧列表。
  useEffect(() => {
    const onPageActive = (event) => { if (event.detail?.route === '/files') load(); };
    window.addEventListener('workbench:page-active', onPageActive);
    return () => window.removeEventListener('workbench:page-active', onPageActive);
  }, [load]);

  const table = useSortedRows(rows, ['name', 'type'], { field: 'created_at', direction: 'desc' }, 20);

  const remove = async () => {
    if (!deleteTarget) return;
    try {
      await apiClient.deleteFile(deleteTarget.id);
      toast('文件已删除');
      setDeleteTarget(null);
      await load();
    } catch (deleteError) {
      toast(deleteError.message || '删除失败，请稍后重试', 'warning');
      setDeleteTarget(null);
    }
  };

  return (
    <div>
      <PageHeader eyebrow="生成结果" title={conversationId !== undefined ? '本对话的图像' : '素材库'} description="只展示模型生成的图片。上传的参考图保留在原对话中，不在此处展示。" />
      <section className="panel data-panel">
        {error ? <ErrorState title="图片列表加载失败" description={error.message} onRetry={load} /> : loading ? <SkeletonRows count={6} columns={4} /> : !rows.length ? <EmptyState title="还没有生成图片" description="在 Agent 对话中生成图片后，结果会自动显示在这里。" action={<a className="primary-button" href="#/agent">前往 Agent 协作</a>} /> : (
          <>
            <div className="table-toolbar"><div className="search-box"><Search size={17} /><input value={table.query} onChange={(event) => table.setQuery(event.target.value)} placeholder="搜索文件名或类型" /></div><select value={table.filter} onChange={(event) => table.setFilter(event.target.value)}><option value="all">全部类型</option><option>Excel</option><option>PDF</option><option>CSV</option><option>压缩包</option><option>图片</option><option>视频</option></select></div>
            <div className="file-gallery">{table.pageRows.map((file) => {
              return <article className="file-gallery-card" key={file.id}>
                <FilePreview file={file} onOpen={setPreview} />
                <div className="file-gallery-info">
                <strong title={file.name}>{file.name}</strong><small>{file.type} · {file.sizeText} · {file.uploadedAt}</small>
                <small>{file.origin === 'generated_image' ? `AI 生成图片${file.versions.map(version => ` · 版本 ${version.version}：${({accepted:'已采用',rejected:'已拒绝',pending:'待审核'})[version.review_status] || '状态待核对'}`).join('')}` : file.origin === 'task_export' ? '任务结果归档' : file.origin === 'uploaded' ? '用户上传' : '来源类型待核对'}</small>
                <small>来源：{file.sources.length ? file.sources.map(source => <a key={`${source.id}:${source.message_id || ''}`} href={`#/agent?conversation=${encodeURIComponent(source.id)}${source.message_id ? `&message=${encodeURIComponent(source.message_id)}` : ''}`} onClick={onOpenConversation ? (event) => { event.preventDefault(); onOpenConversation(source.id, source.message_id); } : undefined}>{source.title} </a>) : '未关联对话（独立上传或来源记录已删除）'}</small>
                {file.tasks.length > 0 && <small>任务：{file.tasks.map(task => <a key={task.id} href={`#/tasks?id=${encodeURIComponent(task.id)}`}>{task.title} </a>)}</small>}
                {file.tasks.length > 0 && file.sources.length > 0 && !file.sources.some(source => source.message_id) && <small>未找到对应结果消息，可查看来源对话或任务记录。</small>}
                {!file.available && <small role="status">文件不可用，请核对存储</small>}
              </div><div className="row-actions file-gallery-actions">
                {file.available && <a className="icon-button" href={`/api/files/${file.id}/content`} download={file.name} aria-label={`下载 ${file.name}`}><Download size={17} /></a>}
                <button className="icon-button danger" aria-label={`删除 ${file.name}`} onClick={() => setDeleteTarget(file)}><Trash2 size={17} /></button>
              </div></article>;
            })}</div>
            {!table.total ? <EmptyState title="没有匹配的文件" description="换一个关键词或重新选择文件类型。" /> : <div className="table-footer"><span>共 {table.total} 个文件</span><Pagination page={table.page} pages={table.pages} onChange={table.setPage} /></div>}
          </>
        )}
      </section>
      <Modal open={Boolean(preview)} onClose={() => setPreview(null)} title="图片预览" description={preview?.name} size="wide" id="file-image-preview" footer={preview && <a className="secondary-button" href={`/api/files/${encodeURIComponent(preview.id)}/content`} download={preview.name}><Download size={16} />下载原图</a>}>
        {preview && <img className="file-gallery-original" src={`/api/files/${encodeURIComponent(preview.id)}/content`} alt={preview.name} />}
      </Modal>
      <Modal open={Boolean(deleteTarget)} onClose={() => setDeleteTarget(null)} title="删除文件记录" description={deleteTarget?.name} id="delete-file-dialog" footer={<><button className="secondary-button" onClick={() => setDeleteTarget(null)}>取消</button><button className="danger-button" onClick={remove}>确认删除</button></>}><p className="modal-copy">删除后，该文件将无法再访问或下载；审计记录仍会保留本次删除动作。</p></Modal>
    </div>
  );
}

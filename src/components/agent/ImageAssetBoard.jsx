import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, Image as ImageIcon, RefreshCw } from 'lucide-react';
import { apiClient } from '../../services/apiClient';
import { TextQualityStatus } from './TextQualityStatus';

const statusCopy = {
  accepted: '已采用',
  rejected: '已放弃',
  pending: '待审阅',
};

function DesignSkillSource({ slot }) {
  const source = slot?.visual_skill;
  const labels = {
    'xinghe-ecommerce-creative-image-ark': '创意主图',
    'xinghe-ecommerce-detail-ark': '国内详情图',
  };
  const label = typeof source?.name === 'string' && Object.hasOwn(labels, source.name) ? labels[source.name] : null;
  if (!label || typeof source.version !== 'string' || !/^[A-Za-z0-9._-]{1,64}$/.test(source.version)
    || typeof source.content_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(source.content_sha256)) return null;
  return <small aria-label="设计技能">设计技能：{label} · {source.version}
    {slot.target_aspect_ratio === '1:1' ? ' · 目标比例 1:1' : null}
    {slot.target_aspect_ratio === '3:4' && !slot.generation_size ? ' · 目标比例 3:4 · 尺寸待适配（仅规划）' : null}
  </small>;
}

export function ImageVersionCard({ item, onReview, busy = false }) {
  const [broken, setBroken] = useState(false);
  const available = item.status === 'completed' && item.file_available !== false && item.file_url && !broken;
  return <article className={item.accepted ? 'accepted' : ''}>
    {available ? <>
      <a className="agent-generated-image" href={item.preview_url || item.file_url} target="_blank" rel="noopener noreferrer" aria-label={`查看 ${item.slot_key} 第 ${item.version} 版原图`}><img src={item.preview_url || item.file_url} alt={`${item.slot_key} 第 ${item.version} 版`} loading="lazy" onError={() => setBroken(true)} /></a>
      <div className="agent-export-actions"><a className="agent-export-chip" href={item.preview_url || item.file_url} target="_blank" rel="noopener noreferrer">查看原图</a><a className="agent-export-chip" href={item.file_url} download>下载原图</a></div>
    </> : <p role="status">文件不可用，请刷新或在文件中心核对。不会自动重新生图。</p>}
    <div className="agent-image-meta"><header><strong>版本 {item.version}</strong><span className={item.review_status}>{statusCopy[item.review_status] || item.review_status}</span></header><p>{item.prompt}</p><small>参考图 {item.reference_file_ids?.length || 0} 张 · AI 生成，请核对商品真实性</small></div>
    {available && <div className="agent-image-review-actions">
      <TextQualityStatus quality={item.text_quality}/>
      <button type="button" className="primary-button compact" disabled={busy || item.accepted || !onReview} onClick={() => onReview(item, 'accept')}>采用此版本</button>
      <button type="button" className="secondary-button compact" disabled={busy || item.review_status === 'rejected' || !onReview} onClick={() => onReview(item, 'reject')}>拒绝此版本</button>
    </div>}
  </article>;
}

export function ImageAssetBoard({ taskId, plan, refreshKey, client = apiClient }) {
  const slots = useMemo(() => [
    ...(plan?.main_images || []),
    ...(plan?.detail_images || []),
    ...(plan?.sku_images || []),
  ], [plan]);
  const [selectedSlot, setSelectedSlot] = useState(slots[0]?.slot_key || 'main-1');
  const selectedPlan = slots.find((item) => item.slot_key === selectedSlot) || slots[0];
  const [images, setImages] = useState([]);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const requestRef = useRef(0);
  const reviewLock = useRef(false);
  const [reviewing, setReviewing] = useState(false);
  const review = async (item, action) => {
    if (reviewLock.current) return;
    const message = action === 'accept'
      ? `采用 ${item.slot_key} 第 ${item.version} 版？这不会自动发布商品。`
      : `拒绝 ${item.slot_key} 第 ${item.version} 版？文件会保留，不会自动重新生图或收费。`;
    if (!window.confirm(message)) return;
    reviewLock.current = true;
    setReviewing(true);
    const requestId = requestRef.current;
    try {
      await (action === 'accept' ? client.acceptImage(item.image_call_id) : client.rejectImage(item.image_call_id));
      if (requestId === requestRef.current) await refresh();
    } catch (nextError) {
      if (requestId === requestRef.current) setError(nextError);
    } finally {
      reviewLock.current = false;
      setReviewing(false);
    }
  };

  const refresh = async () => {
    if (!taskId) return;
    const requestId = ++requestRef.current;
    setRefreshing(true);
    try {
      const result = await client.listImages(taskId);
      if (requestId !== requestRef.current) return;
      setImages(result);
      setError(null);
    } catch (nextError) {
      if (requestId === requestRef.current) setError(nextError);
    } finally {
      if (requestId === requestRef.current) setRefreshing(false);
    }
  };

  useEffect(() => {
    setImages([]);
    setSelectedSlot(slots[0]?.slot_key || 'main-1');
    refresh();
    return () => { requestRef.current += 1; };
  }, [taskId, refreshKey]);
  const selectedImages = images.filter((item) => item.slot_key === selectedSlot);
  if (!taskId || !slots.length) return null;

  return (
    <section className="agent-asset-board" aria-label="商品素材审阅">
      <header>
        <div><span><ImageIcon size={17} /></span><div><strong>商品素材看板</strong><small>生成结果必须由你明确采用；采用不会自动发布到外部平台。下载是浏览器保存的副本，原文件保留在文件中心。</small><a href={`#/tasks?id=${encodeURIComponent(taskId)}`}>查看此素材任务</a></div></div>
        <button type="button" className="secondary-button compact" onClick={refresh} disabled={refreshing}><RefreshCw size={14} />刷新</button>
      </header>

      <div className="agent-asset-layout">
        <nav aria-label="素材槽位">
          {slots.map((slot) => {
            const versions = images.filter((item) => item.slot_key === slot.slot_key);
            const accepted = versions.some((item) => item.accepted);
            return <button type="button" className={slot.slot_key === selectedSlot ? 'active' : ''} key={slot.slot_key} onClick={() => setSelectedSlot(slot.slot_key)}><span>{slot.slot_key}</span><small>{slot.purpose}</small>{accepted ? <Check size={13} /> : <em>{versions.length}</em>}</button>;
          })}
        </nav>

        <div className="agent-asset-main">
          <div className="agent-image-form">
            <div className="agent-image-context"><span>{selectedPlan?.source_strategy || 'generate'}</span><p>{selectedPlan?.purpose}</p></div>
            <DesignSkillSource slot={selectedPlan} />
            {selectedPlan?.generation_size ? <small>生成尺寸：{selectedPlan.generation_size} 像素 · {selectedPlan.target_aspect_ratio}（以人工审批为准）</small> : null}
            {error ? <div className="agent-image-error">{error.message || '图片操作失败，请稍后重试。'}</div> : null}
            <p className="agent-image-safety-note">生图请在对话中发起并人工批准。已有图片可在下方采用或拒绝；审核不会发布商品或重新生图。</p>
            {selectedPlan?.prompt_brief ? <small>规划提示：{selectedPlan.prompt_brief}</small> : null}
          </div>

          <div className="agent-image-versions">
            {selectedImages.length ? selectedImages.map((item) => <ImageVersionCard key={item.image_call_id} item={item} onReview={review} busy={reviewing || refreshing} />) : <div className="agent-image-empty"><ImageIcon size={25} /><strong>{refreshing ? '正在读取图片记录…' : '这个槽位还没有版本'}</strong><span>在对话中提交生成请求，确认后会在这里显示结果。</span></div>}
          </div>
        </div>
      </div>
    </section>
  );
}

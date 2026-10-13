import { AttachmentPreview } from './AttachmentPreview';
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { isNearBottom } from '../../utils/chatMotion';
import { Bot, Download, LoaderCircle, UserRound, Copy, Trash2, Pencil } from 'lucide-react';
import { messageText } from '../../data/agentModel';
import { ConfirmationCard } from './ConfirmationCard';
import { AgentRunProgress } from './RunProgressCard';
import { ExportActions } from './ExportActions';
import { NativeDetailCard } from './NativeDetailCard';
import { Image25Card } from './Image25Card';

const starters = ['帮我做一张商品主图，清爽一点', '生成一张生活场景商品图', '整理一份商品资料', '比较三家供应商'];

function pad2(value) {
  return String(value).padStart(2, '0');
}

export function formatMessageTime(value, now = new Date()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const clock = `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
  const sameDay = date.toDateString() === now.toDateString();
  if (sameDay) return clock;
  if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}月${date.getDate()}日 ${clock}`;
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${clock}`;
}

const capabilities = [
  { icon: '🖼️', title: '一句话生成商品图', desc: 'image2.5 生图，商品信息可选填，确认后生成一张', prompt: '帮我做一张商品主图，清爽一点' },
  { icon: '📦', title: '整理商品资料', desc: '提取名称、材质、品牌、尺寸等', prompt: '帮我整理这个商品的资料：' },
  { icon: '🏭', title: '比较供应商', desc: '按价格、交期、资质对比推荐', prompt: '比较三家供应商：' },
  { icon: '📋', title: '编制采购清单', desc: '商品、数量、目标价格等', prompt: '做一份采购清单：' },
  { icon: '📊', title: '店铺经营诊断', desc: '资料完整度、询盘响应等', prompt: '诊断一下我店铺的经营状况' },
];

export const structuredCardTypes = new Set(['status', 'question', 'result', 'confirmation', 'error', 'handoff']);

function StructuredAgentCard({ message, confirmation, busy, onApprove, onModify, onReject, conversationId }) {
  const type = structuredCardTypes.has(message.content?.type) ? message.content.type : 'fallback';
  const label = {
    status: '执行状态', question: '需要你的输入', result: '执行结果', confirmation: '等待确认', error: '需要处理', handoff: '人工交接', fallback: 'Agent 消息',
  }[type];
  const exportTaskId = type === 'result' && conversationId ? message.content?.task_id : null;
  return (
    <section className={`agent-structured-card agent-structured-${type}`} data-agent-card-type={type}>
      <small>{label}</small>
      <p>{messageText(message) || '任务状态已更新。'}</p>
      {exportTaskId ? (
        <ExportActions conversationId={conversationId} taskId={exportTaskId} />
      ) : null}
      {type === 'handoff' && message.content?.draft_url ? (
        <p><a href={message.content.draft_url} target="_blank" rel="noreferrer">{message.content.draft_label || '打开草稿页处理人工清单 →'}</a></p>
      ) : null}
      {confirmation && confirmation.action_type !== 'provide_information' ? <ConfirmationCard confirmation={confirmation} busy={busy} onApprove={onApprove} onModify={onModify} onReject={onReject} /> : null}
    </section>
  );
}

export function MessageTimeline({ messages, images = [], sendOrigin, loading, sending, runningTask, conversationId, sourceMessageId, onStarter, onDelete, onEdit, pendingConfirmation, onApprove, onModify, onReject }) {
  const [actionNotice, setActionNotice] = useState('');
  const bottomRef = useRef(null);
  const timelineRef = useRef(null);
  const followRef = useRef(true);
  const previousIds = useRef(null);
  const locatedSource = useRef(null);
  const [unread, setUnread] = useState(false);
  const jumpToLatest = (smooth = true) => {
    const scroll = timelineRef.current?.closest('.agent-conversation-scroll');
    if (!scroll) return;
    followRef.current = true;
    setUnread(false);
    scroll.scrollTo({top: scroll.scrollHeight, behavior: smooth && !window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'smooth' : 'auto'});
  };
  const liveConfirmationMessageId = pendingConfirmation?.id
    ? messages.reduce((latestId, message) => (
      message?.role === 'assistant' && message.content?.type !== 'chat' && message.content?.confirmation?.id === pendingConfirmation.id
        ? message.id
        : latestId
    ), null)
    : null;
  useEffect(() => {
    const scroll = timelineRef.current?.closest('.agent-conversation-scroll');
    if (!scroll) return;
    const onScroll = () => { followRef.current = isNearBottom(scroll); if (followRef.current) setUnread(false); };
    scroll.addEventListener('scroll', onScroll, {passive:true});
    return () => scroll.removeEventListener('scroll', onScroll);
  }, [loading, messages.length === 0]);
  useLayoutEffect(() => {
    if (loading) return;
    if (!timelineRef.current) { if (!messages.length) previousIds.current = new Set(); return; }
    const ids = new Set(messages.map(message => message.clientKey || message.id));
    const initial = previousIds.current === null;
    const added = messages.filter(message => !previousIds.current?.has(message.clientKey || message.id));
    const outgoing = added.some(message => message.optimistic);
    if (outgoing) jumpToLatest(false);
    if (!initial && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      timelineRef.current.querySelectorAll('[data-message-id]').forEach(element => {
        if (previousIds.current.has(element.dataset.messageId)) return;
        const user = element.classList.contains('user');
        const message = added.find(item => (item.clientKey || item.id) === element.dataset.messageId);
        if (message?.optimistic && sendOrigin) {
          const bubble = element.querySelector(':scope > div');
          const target = bubble.getBoundingClientRect();
          bubble.animate([
            {opacity:.35,transformOrigin:'top left',transform:`translate(${sendOrigin.left-target.left}px, ${sendOrigin.top-target.top}px) scale(${Math.min(1.4,Math.max(.7,sendOrigin.width/Math.max(target.width,1)))}, .65)`,borderRadius:'24px'},
            {opacity:1,transformOrigin:'top left',transform:'none',borderRadius:'18px'}
          ],{duration:320,easing:'cubic-bezier(.16,1,.3,1)'});
          return;
        }
        element.animate([{opacity:0,transform:`translate(${user ? 18 : 0}px, ${user ? 28 : 12}px) scale(.98)`},{opacity:1,transform:'none'}],{duration:user ? 280 : 220,easing:'cubic-bezier(.2,.7,.2,1)'});
      });
    }
    if (!outgoing && (initial || followRef.current)) jumpToLatest(!initial);
    else if (!outgoing && added.length) setUnread(true);
    previousIds.current = ids;
  }, [messages, sending, loading]);

  useLayoutEffect(() => {
    if (loading || !sourceMessageId) { locatedSource.current = null; return; }
    const key = `${conversationId}:${sourceMessageId}`;
    if (locatedSource.current === key) return;
    const target = [...(timelineRef.current?.querySelectorAll('[data-source-message-id]') || [])].find(el => el.dataset.sourceMessageId === sourceMessageId);
    if (target) {
      followRef.current = false;
      target.scrollIntoView({block:'center', behavior:'auto'});
      target.focus({preventScroll:true});
    }
    locatedSource.current = key;
  }, [conversationId, sourceMessageId, messages, loading]);

  if (loading) {
    return <div className="agent-timeline agent-loading"><LoaderCircle className="spin" size={22} /><span>正在恢复会话…</span></div>;
  }

  if (!messages.length) {
    return (
      <div className="agent-timeline agent-empty">
        {sourceMessageId && <p role="status">来源消息已删除或不可用，文件与任务记录仍可单独查看。</p>}
        <div className="agent-empty-content">
          <div><strong>告诉 Agent 你想完成什么</strong><p>我会像聊天一样理解你的需求，调用专业业务技能，并在执行外部操作前等你确认。</p><p>制作商品详情长图：先上传商品图片，再告诉我「做一个京东电商商品图」。</p></div>
          <div className="agent-capabilities">
            {capabilities.map((item) => (
              <button type="button" key={item.title} className="agent-capability-card" onClick={() => onStarter(item.prompt)}>
                <span className="agent-capability-icon">{item.icon}</span>
                <div><strong>{item.title}</strong><small>{item.desc}</small></div>
              </button>
            ))}
          </div>
          <div className="agent-starters">{starters.map((item) => <button type="button" key={item} onClick={() => onStarter(item)}>{item}</button>)}</div>
        </div>
      </div>
    );
  }

  return (
    <div className="agent-timeline" aria-live="polite" ref={timelineRef}>
      {sourceMessageId && !messages.some(message => message.id === sourceMessageId) && <p role="status">来源消息已删除或不可用，文件与任务记录仍可单独查看。</p>}
      {messages.map((message) => {
        const assistant = message.role === 'assistant';
        return (
          <article className={`agent-message ${assistant ? 'assistant' : 'user'}${message.id === sourceMessageId ? ' agent-source-highlight' : ''}`} tabIndex={message.id === sourceMessageId ? -1 : undefined} key={message.clientKey || message.id} data-message-id={message.clientKey || message.id} data-source-message-id={message.id}>
            <span>{assistant ? <Bot size={16} /> : <UserRound size={16} />}</span>
            <div>
              <header><strong>{assistant ? '1688 Agent' : '你'}</strong>{message.content?.model ? <em>{message.content.model}</em> : null}</header>
              {message.optimistic && <small>正在发送…</small>}
              {assistant && message.content?.ecommerce_job_id ? <Image25Card key={message.content.ecommerce_job_id} jobId={message.content.ecommerce_job_id} text={messageText(message)} /> : assistant && message.content?.native_job_id ? <NativeDetailCard key={message.content.native_job_id} jobId={message.content.native_job_id} text={messageText(message)} /> : assistant && message.content?.detail_page_id ? <><p>{messageText(message)}</p><small>此独立详情长图模块已移除，历史记录保留。</small><p><a href="#/files">到素材库查看已保存文件</a></p></> : assistant && message.content?.type === 'memory_candidate' ? <p>{messageText(message)}</p> : assistant && !['chat', 'memory_query'].includes(message.content?.type) && typeof message.content?.type === 'string' ? <StructuredAgentCard
                message={message}
                confirmation={message.id === liveConfirmationMessageId ? pendingConfirmation : null}
                busy={sending}
                onApprove={onApprove}
                onModify={onModify}
                onReject={onReject}
                conversationId={conversationId}
              /> : <p>{messageText(message)}</p>}
              {assistant && Array.isArray(message.content?.visual_skill_options) && <div className="agent-starters" aria-label="选择图片用途">{message.content.visual_skill_options.map(option=><button type="button" key={option.label} disabled={sending || message.id!==messages.at(-1)?.id} onClick={()=>onStarter?.(option.prompt)}>{option.label}</button>)}</div>}
              {message.content?.usage?.total_tokens ? <small>本次 {message.content.usage.total_tokens} tokens</small> : null}
              {message.content?.attachments?.length ? <div className="agent-attachments">{message.content.attachments.map((file) => <AttachmentPreview key={file.id} file={file}/>)}</div> : null}
              {message.created_at ? <time className="agent-message-time" dateTime={message.created_at}>{formatMessageTime(message.created_at)}</time> : null}
              <div className="agent-message-actions">
                <button type="button" aria-label="复制消息" title="复制" onClick={async()=>{try{await navigator.clipboard.writeText(messageText(message));setActionNotice('');}catch{setActionNotice('复制失败，请手动选择文字复制');}}}><Copy size={15}/></button>
                <button type="button" aria-label="删除消息" title="删除" disabled={sending || !onDelete} onClick={()=>{if(window.confirm('删除这条消息？关联任务、文件和审批记录仍会保留；删除不能撤销已执行的操作。'))onDelete(message.id);}}><Trash2 size={15}/></button>
                <button type="button" aria-label="重新编辑消息" title="重新编辑" disabled={sending || !onEdit} onClick={()=>onEdit(messageText(message))}><Pencil size={15}/></button>
              </div>
              {assistant && message.content?.type === 'result' && <div className="agent-inline-images">{images.filter(image => image.task_id === message.content.task_id && image.status === 'completed' && image.file_available && image.preview_url).map(image => <figure key={image.image_call_id}><a href={image.preview_url} target="_blank" rel="noreferrer"><img src={image.preview_url} alt={`${image.slot_key} 第${image.version}版`} loading="lazy"/></a><figcaption>{image.slot_key} · 第{image.version}版 <a href={image.file_url} download>下载原图</a></figcaption></figure>)}</div>}
            </div>
          </article>
        );
      })}
      {sending ? <article className="agent-message assistant"><span><Bot size={16} /></span><div><header><strong>1688 Agent</strong></header>{runningTask ? <AgentRunProgress task={runningTask} /> : <p className="agent-thinking"><i /><i /><i />正在处理</p>}</div></article> : null}
      <div ref={bottomRef} />
      {unread && <button type="button" className="agent-new-messages" onClick={() => jumpToLatest()}>有新消息 · 回到底部 ↓</button>}
      {actionNotice && <small role="status">{actionNotice}</small>}
    </div>
  );
}

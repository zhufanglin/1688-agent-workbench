import { AttachmentPreview } from './AttachmentPreview';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, AudioLines, Bot, Check, GitCompareArrows, History, Mic, PanelRightOpen, Plus, RefreshCw, Send, Sparkles, Square, Zap } from 'lucide-react';
import { useAgentConversation } from '../../hooks/useAgentConversation';
import { modelOptions, recommendModelForText, reasoningOptions } from '../../data/agentModel';
import { MessageTimeline } from './MessageTimeline';
import { AgentTaskRecovery } from './RunProgressCard';
import { VoiceWaveform } from './VoiceWaveform';
import { appendTranscript, createSpeechRecognitionSession } from '../../utils/speechRecognition';
import { AnimatedSelect } from './AnimatedSelect';
import { fieldLabelsJoin } from '../../utils/fieldLabels';
import { newId } from '../../utils/uid';
import { uploadFile } from '../../services/uploadAdapter';
import { WorkspaceFrame } from './WorkspaceFrame';
import ListingPreparation from '../../pages/ListingPreparation';
import { InformationForm } from './InformationForm';
import { apiClient } from '../../services/apiClient';
import './workspace.css';
import './workspace-motion.css';

const effortLabels = { low: '低', medium: '中', high: '高', xhigh: '超高', max: '最大', ultra: '极致' };

export function AgentWorkbench({pageContext=null}) {
  const agent = useAgentConversation();
  const [taskViewOverride, setTaskViewOverride] = useState(null);
  const lastAssistant = [...agent.messages].reverse().find(message => message.role === 'assistant');
  const dialogueKey = `${agent.conversation?.id}:${lastAssistant?.id}`;
  // 恢复卡作用域（2026-10-13）：只在这个会话里任务状态**发生变化**时出现一次；
  // 进会话时已挂着的旧卡住任务不弹（任务本身仍在任务视图可查），用户点"知道了"关闭。
  const recoveryKey = agent.activeTask && ['needs_attention', 'interrupted', 'failed', 'queued'].includes(agent.activeTask.status)
    ? `${agent.activeTask.id}:${agent.activeTask.status}` : null;
  const recoverySeen = useRef(undefined);
  const [recoveryDismissed, setRecoveryDismissed] = useState(null);
  const showRecovery = Boolean(recoveryKey) && recoveryKey !== recoverySeen.current && recoveryDismissed !== recoveryKey;
  useEffect(() => {
    if (recoverySeen.current === undefined) { recoverySeen.current = recoveryKey; return; }
    if (recoveryKey && recoveryKey !== recoverySeen.current) recoverySeen.current = recoveryKey;
  }, [recoveryKey]);
  const chatting = Boolean(agent.pendingConfirmation && lastAssistant?.content?.dialogue_mode === 'conversation' && taskViewOverride !== dialogueKey);
  const [view, setView] = useState('chat');
  const readSourceTarget = () => {
    if (typeof window === 'undefined') return { conversation: null, message: null };
    const params = new URLSearchParams(window.location.hash.split('?')[1] || '');
    return { conversation: params.get('conversation'), message: params.get('message') };
  };
  const [sourceTarget, setSourceTarget] = useState(readSourceTarget);
  useEffect(() => {
    const follow = () => { setSourceTarget(readSourceTarget()); setView('chat'); };
    window.addEventListener('hashchange', follow);
    return () => window.removeEventListener('hashchange', follow);
  }, []);
  const [sendOrigin, setSendOrigin] = useState(null);
  const [conversationImages, setConversationImages] = useState([]);
  useEffect(() => {
    let current = true;
    setConversationImages([]);
    if (agent.conversation?.id) apiClient.listConversationImages(agent.conversation.id).then(items => { if (current) setConversationImages(items); }).catch(() => {});
    return () => { current = false; };
  }, [agent.conversation?.id, agent.messages]);
  const [addOpen, setAddOpen] = useState(false);
  const addRef = useRef(null);
  useEffect(() => {
    const close = (e) => { if (e.key === 'Escape' || (e.type === 'pointerdown' && !addRef.current?.contains(e.target))) setAddOpen(false); };
    document.addEventListener('pointerdown', close); document.addEventListener('keydown', close);
    return () => { document.removeEventListener('pointerdown', close); document.removeEventListener('keydown', close); };
  }, []);
  const [drafts, setDrafts] = useState({});
  const [attachments, setAttachments] = useState({});
  const [sources, setSources] = useState({});
  const fileInputRef = useRef(null);
  const uploadJobs = useRef(new Map());
  useEffect(() => () => uploadJobs.current.forEach((job) => job.cancel()), []);
  const [historySearch, setHistorySearch] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyCollapsed, setHistoryCollapsed] = useState(true);
  const [modelMode, setModelMode] = useState('manual-glm');
  const [reasoningEffort, setReasoningEffort] = useState('low');
  const [recommendation, setRecommendation] = useState(null);
  const [voiceListening, setVoiceListening] = useState(false);
  const [voiceStarting, setVoiceStarting] = useState(false);
  const [voiceInterim, setVoiceInterim] = useState('');
  const [voiceError, setVoiceError] = useState('');
  const [voiceAnalyser, setVoiceAnalyser] = useState(null);
  const voiceSessionRef = useRef(null);
  const composerRef = useRef(null);
  const draftKey = agent.conversation?.id || 'pending';
  const draftKeyRef = useRef(draftKey);
  draftKeyRef.current = draftKey;
  const draft = drafts[draftKey] || '';
  useEffect(() => { const el = composerRef.current; if (el) { el.style.height = 'auto'; el.style.height = `${Math.min(el.scrollHeight, 110)}px`; } }, [draft, view]);
  const currentFiles = attachments[draftKey] || [];
  const filesBlocked = currentFiles.some((item) => item.status !== 'ready');
  const addFiles = (fileList) => {
    const key = draftKey;
    const remaining = Math.max(0, 50 - currentFiles.length);
    Array.from(fileList).slice(0, remaining).forEach((file) => {
      const id = newId();
      const update = (changes) => setAttachments((all) => ({ ...all, [key]: (all[key] || []).map((item) => item.id === id ? { ...item, ...changes } : item) }));
      setAttachments((all) => ({ ...all, [key]: [...(all[key] || []), { id, name: file.name, mimeType: file.type, localFile: file, status: 'uploading', progress: 0 }] }));
      const job = uploadFile(file, { onProgress: (progress) => update({ progress: Math.min(99, Math.round(progress)) }) });
      uploadJobs.current.set(id, job);
      job.promise.then((stored) => {
        if (!stored?.id) throw new Error('上传未返回文件记录，请移除后重新上传。');
        update({ status: 'ready', serverId: stored.id, mimeType: stored.mime_type || file.type, localFile: null, progress: 100 });
      }).catch((error) => update({ status: 'error', error: error.message || '上传失败，请移除后重传。' }))
        .finally(() => uploadJobs.current.delete(id));
    });
  };
  const setDraft = (value) => setDrafts((current) => ({
    ...current,
    [draftKey]: typeof value === 'function' ? value(current[draftKey] || '') : value,
  }));
  const modelMeta = useMemo(() => modelOptions.find((item) => item.value === modelMode), [modelMode]);

  useEffect(() => {
    const efforts = reasoningOptions(modelMode);
    if (!efforts.includes(reasoningEffort)) setReasoningEffort(efforts[0]);
  }, [modelMode, reasoningEffort]);

  useEffect(() => {
    const session = createSpeechRecognitionSession({
      onListeningChange: (listening) => {
        setVoiceListening(listening);
        if (!listening) {
          setVoiceInterim('');
          setVoiceAnalyser(null);
        }
      },
      onInterimTranscript: setVoiceInterim,
      onFinalTranscript: (text) => setDrafts((current) => {
        const key = draftKeyRef.current;
        return { ...current, [key]: appendTranscript(current[key] || '', text) };
      }),
      onError: (error) => setVoiceError(error.message),
    });
    voiceSessionRef.current = session;
    return () => { void session.stop(); };
  }, []);

  const toggleVoice = async () => {
    const session = voiceSessionRef.current;
    if (!session || voiceStarting) return;
    setVoiceError('');
    if (voiceListening) {
      await session.stop();
      return;
    }
    setVoiceStarting(true);
    try {
      const started = await session.start();
      if (started) setVoiceAnalyser(session.getAnalyser());
    } finally {
      setVoiceStarting(false);
    }
  };

  const submit = async (information, fieldSubmission = null) => {
    const isInformation = typeof information === 'string';
    const rawContent = isInformation ? information : draft.trim();
    const baseContent = rawContent;
    const content = baseContent;
    if (!rawContent || agent.sending || agent.loading || agent.switching || filesBlocked) return;
    if (modelMode === 'auto-preview') {
      setRecommendation(recommendModelForText(content));
      return;
    }
    const sendingDraftKey = draftKey;
    const origin = composerRef.current?.getBoundingClientRect();
    setSendOrigin(origin ? {left:origin.left,top:origin.top,width:origin.width,height:origin.height} : null);
    if (!isInformation) setDraft('');
    composerRef.current?.focus({preventScroll:true});
    const sent = await agent.sendMessage({ content, imageModelId: 'configured-default', modelMode, reasoningEffort, information:fieldSubmission, fileIds: currentFiles.map((item) => item.serverId), sourceTaskId: sources[draftKey]?.id || null });
    if (sent) { setRecommendation(null); setAttachments((all) => ({ ...all, [sendingDraftKey]: [] })); setSources((all) => ({ ...all, [sendingDraftKey]: null })); }
    else if (!isInformation) setDrafts(current => ({...current, [sendingDraftKey]: current[sendingDraftKey]?.trim() ? `${rawContent}\n\n${current[sendingDraftKey]}` : rawContent}));
    return sent;
  };

  const recommendedMeta = modelOptions.find((item) => item.value === recommendation);
  const modifyInformation = () => {
    const fields = agent.pendingConfirmation?.missing_fields || [];
    if (fields.length) setDraft(`补充${fieldLabelsJoin(fields)}：`);
    composerRef.current?.focus();
  };
  const historyProps = {
    conversations: agent.conversations,
    activeId: agent.conversation?.id,
    search: historySearch,
    onSearch: setHistorySearch,
    busy: agent.sending || agent.comparing || agent.switching,
    onSelect: async (conversationId) => {
      const selected = await agent.selectConversation(conversationId);
      if (selected) setHistoryOpen(false);
    },
    onNew: async () => {
      const created = await agent.createConversation();
      if (created) setHistoryOpen(false);
    },
    onDelete: agent.deleteConversation,
  };
  return (
    <WorkspaceFrame history={historyProps} view={view} onView={setView}>
    <section className="agent-workbench" data-od-id="agent-workbench">
      <div className={`agent-workbench-body${historyCollapsed ? ' agent-history-collapsed' : ''}`}>
        <div className="agent-workbench-main">

          <div className="agent-conversation-scroll" data-od-id="agent-conversation-scroll" key={`${view}:${agent.conversation?.id || 'new'}`}>
            {agent.error && agent.error.code !== 'product_source_required' ? <div className="agent-error"><AlertTriangle size={17} /><div><strong>{agent.error.message || 'Agent 暂时不可用'}</strong><span>输入内容和附件已保留，请按提示处理后再发送。</span></div><button type="button" onClick={agent.initialize}><RefreshCw size={15} />重连</button></div> : null}

            {view === 'chat' && <MessageTimeline
              messages={agent.messages}
              loading={agent.loading || agent.switching}
              sending={agent.sending}
              runningTask={agent.workProgress}
              conversationId={agent.conversation?.id}
              sourceMessageId={sourceTarget.conversation === agent.conversation?.id ? sourceTarget.message : null}
              onStarter={setDraft}
              images={conversationImages}
              sendOrigin={sendOrigin}
              onDelete={agent.deleteMessage}
              onEdit={(text) => { if (draft.trim() && !window.confirm('输入框已有草稿，是否替换为这条消息？')) return; setDraft(text); composerRef.current?.focus(); }}
              pendingConfirmation={chatting ? null : agent.pendingConfirmation}
              onApprove={() => agent.resolveConfirmation(agent.pendingConfirmation, 'approve')}
              onModify={modifyInformation}
              onReject={() => agent.resolveConfirmation(agent.pendingConfirmation, 'reject')}
            />}

            {view === 'listing' && <div className="ai-listing" aria-label="上架流程">
              <p className="listing-section-help">在对话旁边完成上架全流程：上传资料 → 申请 → 批准 → 写草稿 → 补三项 → 人工发布。Agent 会通过右侧对话同步这里的进展。</p>
              <ListingPreparation />
            </div>}
            {view === 'chat' && showRecovery ? <AgentTaskRecovery task={agent.activeTask} busy={agent.sending} onResume={agent.resumeTask} onBudgetRecovery={agent.recoverBudgetTask} onDismiss={() => setRecoveryDismissed(recoveryKey)} /> : null}

            {recommendation ? <div className="agent-recommendation"><Sparkles size={17} /><div><strong>建议使用 {recommendedMeta?.label}</strong><span>{recommendedMeta?.detail}。这只是建议，尚未调用模型。</span></div><button type="button" onClick={() => { setModelMode(recommendation); setRecommendation(null); }}><Check size={15} />采用建议</button></div> : null}
          </div>

          {view === 'chat' && <div className="agent-composer" data-od-id="agent-composer">
            {chatting && <div className="agent-paused-context"><span>原任务仍待{agent.pendingConfirmation.action_type === 'provide_information' ? '补充信息' : '人工审批'}，可以先聊</span><button type="button" onClick={()=>setTaskViewOverride(dialogueKey)}>返回任务</button></div>}
            <div hidden={chatting}><InformationForm key={`${draftKey}:${agent.pendingConfirmation?.id||'none'}`} confirmation={agent.pendingConfirmation} known={agent.activeTask?.state?.entities||{}} busy={agent.sending||agent.loading||agent.switching||filesBlocked} onSubmit={submit} onUpload={()=>fileInputRef.current?.click()} hasFiles={currentFiles.some(item=>item.status==='ready')} /></div>
            {agent.error?.code === 'product_source_required' ? <div className="agent-source-choice" role="group" aria-label="选择商品资料"><strong>本次使用哪份商品资料？</strong><p>选择后点击发送，当前需求和附件会保留。</p>{agent.error.details?.candidates?.map((item) => <button type="button" key={item.id} className="secondary-button" aria-pressed={sources[draftKey]?.id === item.id} onClick={() => setSources((all) => ({ ...all, [draftKey]: item }))}>{item.title} · {item.id.slice(0, 6)}</button>)}</div> : null}
            {sources[draftKey] ? <small>使用资料：{sources[draftKey].title}<button type="button" onClick={() => setSources((all) => ({ ...all, [draftKey]: null }))}>取消选择</button></small> : null}
            <input ref={fileInputRef} type="file" multiple hidden aria-label="上传任务附件" onChange={(event) => { addFiles(event.target.files); event.target.value = ''; }} />
            {currentFiles.length ? <div className="agent-attachments" aria-live="polite">{currentFiles.map((item) => <div key={item.id} className="composer-attachment"><AttachmentPreview file={item}/><span>{item.status === 'ready' ? '已上传' : item.status === 'uploading' ? `${item.progress}%` : item.error}</span><button type="button" disabled={agent.sending} aria-label={`移除附件 ${item.name}`} onClick={() => { uploadJobs.current.get(item.id)?.cancel(); setAttachments((all) => ({ ...all, [draftKey]: (all[draftKey] || []).filter((file) => file.id !== item.id) })); }}>移除</button></div>)}<small>最多 50 个附件；上传后发送需求才会解析，扫描件和不支持的类型会说明；移除只取消本次引用，已上传文件仍在文件中心。{filesBlocked ? '请等待上传完成，或移除失败附件后再发送。' : ''}</small></div> : null}
            <textarea ref={composerRef} value={draft} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); submit(); } }} placeholder={chatting ? '继续聊，也可以随时回到任务' : agent.pendingConfirmation?.missing_fields?.length ? `可以讨论，或补充：${fieldLabelsJoin(agent.pendingConfirmation.missing_fields)}` : '描述需求，让 Agent 帮你完成'} aria-label="给 Agent 发送消息" rows={1} />
            {voiceListening || voiceStarting ? <div className="agent-voice-listening" aria-live="polite"><VoiceWaveform analyser={voiceAnalyser} /><span>{voiceStarting ? '正在连接麦克风…' : voiceInterim || '正在聆听…'}</span><button type="button" disabled={voiceStarting} onClick={toggleVoice}>{voiceStarting ? '连接中' : '停止'}</button></div> : null}
            {voiceError ? <div className="agent-voice-error" role="alert"><AlertTriangle size={14} />{voiceError}</div> : null}
            <div className="agent-composer-footer">
              <div className="agent-composer-left">
                <div ref={addRef} className="ai-add"><button type="button" className="agent-icon-button" aria-label="添加资料" aria-expanded={addOpen} onClick={() => setAddOpen(!addOpen)}><Plus size={19} /></button>{addOpen && <div className="ai-add-menu"><button disabled={agent.sending || agent.loading || agent.switching || currentFiles.length >= 50} onClick={() => { fileInputRef.current?.click(); setAddOpen(false); }}>上传文件</button></div>}</div>
              </div>
              <div className="agent-composer-right">
                <AnimatedSelect className="agent-model-select" value={modelMode} options={modelOptions} onChange={(value) => { setModelMode(value); setRecommendation(null); }} ariaLabel="选择对话模型" odId="model-menu-trigger" leading={<Zap size={16} />} />
                <button type="button" className={`agent-icon-button agent-mic-button${voiceListening || voiceStarting ? ' is-listening' : ''}`} aria-label={voiceStarting ? '正在连接麦克风' : voiceListening ? '停止语音输入' : '开始语音输入'} title={voiceStarting ? '正在连接麦克风' : voiceListening ? '停止语音输入' : '开始语音输入'} disabled={voiceStarting} onClick={toggleVoice}>{voiceListening ? <Square size={15} fill="currentColor" /> : <Mic size={18} />}</button>
                <button type="button" className={`agent-send-or-voice${voiceListening || voiceStarting ? ' is-listening' : ''}`} aria-label={draft.trim() ? '发送消息' : voiceStarting ? '正在连接麦克风' : voiceListening ? '停止语音输入' : '开始语音输入'} disabled={voiceStarting || (Boolean(draft.trim()) && (agent.sending || agent.loading || agent.switching))} onClick={draft.trim() ? submit : toggleVoice}><span className="agent-action-symbol" key={draft.trim() ? 'send' : voiceListening ? 'stop' : 'voice'}>{draft.trim() ? <Send size={18} /> : voiceListening ? <Square size={15} fill="currentColor" /> : <AudioLines size={20} />}</span></button>
              </div>
            </div>
          </div>}
        </div>

      </div>

    </section>
    </WorkspaceFrame>
  );
}

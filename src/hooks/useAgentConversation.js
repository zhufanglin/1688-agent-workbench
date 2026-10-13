import { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from '../services/apiClient';
import { applyAssistantAction } from '../utils/assistantActions';
import { approveAndResumeAgentTask, reduceAgentTurn, stateFromAgentMessages, currentTaskFromDetail } from '../data/agentConversationState';
import { newId } from '../utils/uid';

export function useAgentConversation(client = apiClient) {
  const [conversation, setConversation] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(true);
  const [switching, setSwitching] = useState(false);
  const [sending, setSending] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [error, setError] = useState(null);
  const [workProgress, setWorkProgress] = useState(null);
  const [agentTurn, setAgentTurn] = useState({
    activeTask: null,
    currentStep: null,
    pendingConfirmation: null,
    agentActions: [],
  });
  const detailRequestRef = useRef(0);
  const sendLock = useRef(false);
  const messageKeys = useRef(new Map());

  const refresh = useCallback(async (conversationId) => {
    const requestId = ++detailRequestRef.current;
    const detail = await client.getConversation(conversationId);
    if (requestId === detailRequestRef.current) {
      setConversation(detail);
      const nextMessages = Array.isArray(detail?.messages) ? detail.messages.map(message => ({...message, clientKey: messageKeys.current.get(message.id) || message.id})) : [];
      setMessages(nextMessages);
      const restoredTurn = stateFromAgentMessages(nextMessages);
      if (restoredTurn.activeTask?.id) {
        const currentTask = await client.getTask(restoredTurn.activeTask.id);
        restoredTurn.activeTask = currentTaskFromDetail(currentTask);
      }
      if (restoredTurn.pendingConfirmation?.id) {
        try {
          const currentConfirmation = await client.getConfirmation(restoredTurn.pendingConfirmation.id);
          if (currentConfirmation?.status !== 'pending') {
            restoredTurn.pendingConfirmation = null;
            restoredTurn.agentActions = [];
          }
        } catch {
          restoredTurn.pendingConfirmation = null;
          restoredTurn.agentActions = [];
        }
      }
      if (requestId === detailRequestRef.current) setAgentTurn(restoredTurn);
    }
    return detail;
  }, [client]);

  const refreshHistory = useCallback(async () => {
    const history = await client.listConversations();
    if (!Array.isArray(history)) throw new Error('后端未返回会话列表');
    setConversations(history);
    return history;
  }, [client]);

  const initialize = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const history = await refreshHistory();
      const requestedId = new URLSearchParams(window.location.hash.split('?')[1] || '').get('conversation');
      const active = history.find(item => item.id === requestedId) || history[0] || await client.createConversation({
        title: '新对话',
        model_mode: 'manual-glm',
      });
      if (!active?.id) throw new Error('无法创建 Agent 会话');
      if (!history.length) setConversations([active]);
      await refresh(active.id);
    } catch (nextError) {
      setError(nextError);
    } finally {
      setLoading(false);
    }
  }, [client, refresh, refreshHistory]);

  useEffect(() => { initialize(); }, [initialize]);
  useEffect(() => {
    const followSource = () => {
      const id = new URLSearchParams(window.location.hash.split('?')[1] || '').get('conversation');
      if (id && id !== conversation?.id && !sending && !switching) refresh(id).catch(setError);
    };
    window.addEventListener('hashchange', followSource);
    return () => window.removeEventListener('hashchange', followSource);
  }, [conversation?.id, sending, switching, refresh]);

  // 等待真实任务推进时，轮询后端执行步骤状态以渲染真实进度条。
  // 后端每一步骤会在模型调用前 commit running 状态，因此可被此轻量请求读取。
  useEffect(() => {
    if (!conversation?.id) {
      setWorkProgress(null);
      return undefined;
    }
    let disposed = false;
    let timer = 0;
    let sawRunning = false;
    const tick = async () => {
      if (disposed) return;
      try {
        const payload = await client.getAgentWorkStatus(conversation.id);
        if (disposed) return;
        setWorkProgress(payload?.running && payload?.task ? payload.task : null);
        if (payload?.running && payload?.task) {
          sawRunning = true;
        } else if (sawRunning) {
          sawRunning = false;
          await refresh(conversation.id);
          await refreshHistory();
        }
      } catch {
        // 瞬时网络/服务抖动：保留上一次已知进度，避免误清空
      }
      if (!disposed) timer = window.setTimeout(tick, 1500);
    };
    tick();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      setWorkProgress(null);
    };
  }, [client, conversation?.id, refresh, refreshHistory]);

  const selectConversation = async (conversationId) => {
    if (!conversationId || conversationId === conversation?.id || sending || comparing || switching) return false;
    setSwitching(true);
    setError(null);
    try {
      await refresh(conversationId);
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      setSwitching(false);
    }
  };

  const createConversation = async () => {
    if (sending || comparing || switching) return false;
    setSwitching(true);
    setError(null);
    try {
      const created = await client.createConversation({ title: '新对话', model_mode: 'manual-glm' });
      if (!created?.id) throw new Error('无法创建 Agent 会话');
      setConversations((current) => [created, ...current]);
      await refresh(created.id);
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      setSwitching(false);
    }
  };

  const deleteConversation = async (conversationId) => {
    if (!conversationId || sending || comparing || switching) return false;
    const deletingActive = conversationId === conversation?.id;
    setSwitching(true);
    setError(null);
    try {
      await client.deleteConversation(conversationId);
      const remaining = await refreshHistory();
      if (deletingActive) {
        const next = remaining[0] || await client.createConversation({
          title: '新对话',
          model_mode: 'manual-glm',
        });
        if (!next?.id) {
          setConversation(null);
          setMessages([]);
          return true;
        }
        if (!remaining.length) setConversations([next]);
        await refresh(next.id);
      }
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      setSwitching(false);
    }
  };

  const sendMessage = async ({ content, modelMode, reasoningEffort, fileIds = [], sourceTaskId = null, information = null, imageSizes = null, imageModelId = 'configured-default' }) => {
    if (!conversation?.id || sending || workProgress || sendLock.current) return false;
    sendLock.current = true;
    const optimisticId = `pending-${newId()}`;
    setMessages(current => [...current, {id: optimisticId, role:'user', content:{text:content}, optimistic:true, created_at:new Date().toISOString()}]);
    setSending(true);
    setError(null);
    try {
      const turn = await client.sendAgentMessage(conversation.id, {
        content,
        page_path: window.location.hash.replace(/^#/, '').split('?')[0] || '/dashboard',
        model_mode: modelMode,
        reasoning_effort: reasoningEffort,
        file_ids: fileIds,
        source_task_id: sourceTaskId,
        ...(information ? {information} : {}),
        ...(imageSizes ? {image_sizes:imageSizes} : {}),
        ...(imageModelId !== 'configured-default' ? {image_model_id:imageModelId} : {}),
      });
      if (turn.user?.id) messageKeys.current.set(turn.user.id, optimisticId);
      setAgentTurn((current) => reduceAgentTurn(current, turn));
      await refresh(conversation.id);
      await refreshHistory();
      applyAssistantAction(turn.client_action);
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      sendLock.current = false;
      setMessages(current => current.filter(message => message.id !== optimisticId));
      setSending(false);
    }
  };

  const resumeTask = async (taskId, { allowWhileSending = false } = {}) => {
    if (!taskId || (sending && !allowWhileSending)) return false;
    setSending(true);
    setError(null);
    try {
      const turn = await client.resumeTask(taskId);
      setAgentTurn((current) => reduceAgentTurn(current, turn));
      if (conversation?.id) await refresh(conversation.id);
      await refreshHistory();
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      setSending(false);
    }
  };

  const resolveConfirmation = async (confirmation, decision) => {
    if (!confirmation?.id || sending) return false;
    setSending(true);
    setError(null);
    try {
      const payload = {
        version: confirmation.version,
        idempotency_key: globalThis.crypto?.randomUUID?.() || `confirm-${Date.now()}-${Math.random()}`,
      };
      if (decision === 'approve') {
        const turn = await approveAndResumeAgentTask({
          client,
          confirmation,
          activeTaskId: agentTurn.activeTask?.id,
          idempotencyKey: payload.idempotency_key,
          refresh: async () => {
            if (conversation?.id) await refresh(conversation.id);
            await refreshHistory();
          },
        });
        setAgentTurn((current) => reduceAgentTurn(current, turn));
        return true;
      }
      await client.rejectConfirmation(confirmation.id, { ...payload, reason: '在 Agent 对话中拒绝' });
      setAgentTurn((current) => ({ ...current, pendingConfirmation: null, agentActions: [] }));
      if (conversation?.id) await refresh(conversation.id);
      await refreshHistory();
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      setSending(false);
    }
  };

  const compareModels = async ({ message, modelModes, reasoningEffort }) => {
    if (!conversation?.id || comparing) return false;
    setComparing(true);
    setError(null);
    try {
      await client.compareModels(conversation.id, {
        message,
        model_modes: modelModes,
        reasoning_effort: reasoningEffort,
      });
      await refresh(conversation.id);
      await refreshHistory();
      return true;
    } catch (nextError) {
      setError(nextError);
      return false;
    } finally {
      setComparing(false);
    }
  };

  return {
    recoverBudgetTask: async (id) => {
      if (sending || switching || workProgress) return false;
      setSending(true);
      try { await client.recoverBudgetTask(id); await refresh(conversation.id); await refreshHistory(); return true; }
      catch (nextError) { setError(nextError); return false; }
      finally { setSending(false); }
    },
    deleteMessage: async (id) => {
      if (!conversation?.id || sending || switching || workProgress) return false;
      const conversationId = conversation.id;
      setSending(true);
      try { await client.deleteMessage(conversationId, id); await refresh(conversationId); return true; }
      catch (nextError) { setError(nextError); return false; }
      finally { setSending(false); }
    },
    conversation,
    conversations,
    messages,
    loading,
    switching,
    sending: sending || Boolean(workProgress),
    comparing,
    error,
    workProgress,
    activeTask: agentTurn.activeTask,
    currentStep: agentTurn.currentStep,
    pendingConfirmation: agentTurn.pendingConfirmation,
    agentActions: agentTurn.agentActions,
    initialize,
    createConversation,
    selectConversation,
    deleteConversation,
    sendMessage,
    resumeTask,
    resolveConfirmation,
    compareModels,
  };
}

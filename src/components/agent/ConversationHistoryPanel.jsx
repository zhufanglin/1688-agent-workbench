import React, { useEffect, useMemo, useRef } from 'react';
import { Clock3, MessageSquareText, PanelRightClose, Plus, Search, Trash2, X } from 'lucide-react';
import { filterConversations, formatConversationTime, groupConversations } from '../../data/conversationHistory';

export function ConversationHistoryPanel({
  conversations = [],
  activeId,
  search,
  onSearch,
  onSelect,
  onNew,
  onDelete,
  busy,
  odId = 'conversation-history',
  onClose,
  onCollapse,
}) {
  const filtered = useMemo(() => filterConversations(conversations, search), [conversations, search]);
  const groups = useMemo(() => groupConversations(filtered), [filtered]);
  return (
    <aside className="conversation-history" data-od-id={odId} aria-label="历史对话">
      <header>
        <div><MessageSquareText size={17} /><strong>历史对话</strong></div>
        <div className="conversation-history-header-actions">
          {onCollapse ? <button type="button" className="conversation-history-close" title="收起历史对话" aria-label="收起历史对话" onClick={onCollapse}><PanelRightClose size={17} /></button> : null}
          {onClose ? <button type="button" className="conversation-history-close" aria-label="关闭历史对话" onClick={onClose}><X size={18} /></button> : null}
        </div>
      </header>
      <button type="button" className="conversation-new-button" onClick={onNew} disabled={busy}><Plus size={16} />新建对话</button>
      <label className="conversation-history-search">
        <Search size={14} />
        <input value={search} onChange={(event) => onSearch(event.target.value)} aria-label="搜索历史对话" placeholder="搜索对话" />
      </label>
      <div className="conversation-history-list">
        {groups.map((group) => (
          <section key={group.label}>
            <h3>{group.label}</h3>
            {group.items.map((conversation) => (
              <div className="conversation-history-entry" key={conversation.id}>
                <button
                  type="button"
                  className={`conversation-history-item${conversation.id === activeId ? ' is-active' : ''}`}
                  aria-current={conversation.id === activeId ? 'true' : undefined}
                  disabled={busy && conversation.id !== activeId}
                  onClick={() => onSelect(conversation.id)}
                >
                  <span className="conversation-history-item-heading">
                    <strong>{conversation.title || '新对话'}</strong>
                    {conversation.pending_confirmation_count > 0 ? <em>待确认 {conversation.pending_confirmation_count}</em> : null}
                  </span>
                  <span className="conversation-history-preview">{conversation.last_message_preview || '暂无消息'}</span>
                  <small><Clock3 size={11} />{formatConversationTime(conversation.updated_at)}</small>
                </button>
                {onDelete ? (
                  <button
                    type="button"
                    className="conversation-history-delete"
                    title="删除该对话"
                    aria-label={`删除对话“${conversation.title || '新对话'}”`}
                    disabled={busy}
                    onClick={() => onDelete(conversation.id)}
                  >
                    <Trash2 size={13} />
                  </button>
                ) : null}
              </div>
            ))}
          </section>
        ))}
        {!groups.length ? <div className="conversation-history-empty">没有找到相关对话</div> : null}
      </div>
    </aside>
  );
}

export function ConversationHistoryDrawer(props) {
  const { open, onClose } = props;
  const drawerRef = useRef(null);
  const returnFocusRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    returnFocusRef.current = document.activeElement;
    const drawer = drawerRef.current;
    drawer?.querySelector('button, input')?.focus();
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== 'Tab' || !drawer) return;
      const focusable = [...drawer.querySelectorAll('button:not(:disabled), input:not(:disabled)')];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      returnFocusRef.current?.focus?.();
    };
  }, [open, onClose]);

  return (
    <div className={`conversation-history-drawer${open ? ' is-open' : ''}`} aria-hidden={!open}>
      <button type="button" className="conversation-history-scrim" aria-label="关闭历史对话" tabIndex={open ? 0 : -1} onClick={onClose} />
      <div ref={drawerRef} className="conversation-history-drawer-panel" role="dialog" aria-modal="true" aria-label="历史对话抽屉">
        <ConversationHistoryPanel {...props} odId={undefined} onClose={onClose} />
      </div>
    </div>
  );
}

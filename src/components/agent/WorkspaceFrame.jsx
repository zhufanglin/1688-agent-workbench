import React, { useEffect, useRef, useState } from 'react';
import { Plus, X, History, PackageCheck, MessageSquare } from 'lucide-react';

/**
 * Agent 工作区的外壳。
 *
 * 阶段4（2026-10-10）**去壳改造**：本组件原本自带一条竖向侧栏（新聊天/资料库/最近对话），
 * 被挂进主壳（任务中心的 Shell）之后就成了"侧栏套侧栏、页面套页面"。
 * 现在改为**嵌入式单列布局**：竖侧栏整体移除，导航收成顶部一条横向工具条
 * （新聊天 / 历史 / 对话 / 图像 / 资料库 / 上架流程），内容由主壳侧栏统领导航。
 * 历史搜索对话框保留（历史里可选中并切换会话）。
 */
export function WorkspaceFrame({ children, history, view, onView }) {
  const [searchOpen, setSearchOpen] = useState(false);
  const dialog = useRef(null);
  const navigate = (next) => { onView(next); };
  const select = async (id) => { await history.onSelect(id); setSearchOpen(false); };
  useEffect(() => { if (searchOpen) dialog.current?.showModal(); }, [searchOpen]);
  const items = history.conversations.filter((item) => (item.title || '').toLowerCase().includes(history.search.toLowerCase()));
  const navButton = (target, label, Icon) => (
    <button
      className={view === target ? 'active' : ''}
      onClick={() => navigate(target)}
      aria-label={label}
      title={label}
    >
      <Icon size={17} /><span>{label}</span>
    </button>
  );
  return <div className="ai-workspace ai-embedded">
    <main className="ai-main">
      <div className="ai-embedded-toolbar" role="toolbar" aria-label="Agent 导航">
        <button
          disabled={history.busy}
          onClick={async () => { await history.onNew(); navigate('chat'); }}
          title="开始新对话"
        ><Plus size={16} /><span>新聊天</span></button>
        <button onClick={() => setSearchOpen(true)} title="搜索并切换历史对话">
          <History size={16} /><span>历史</span>
        </button>
        <span className="ai-toolbar-divider" aria-hidden="true" />
        {navButton('chat', '对话', MessageSquare)}
        {navButton('listing', '上架流程', PackageCheck)}
      </div>
      {children}
      <dialog className="ai-search-dialog" ref={dialog} onClose={() => setSearchOpen(false)} onClick={(event) => { if (event.target === dialog.current) dialog.current.close(); }}>
        <header><h2>搜索聊天</h2><button aria-label="关闭搜索" onClick={() => dialog.current.close()}><X size={20} /></button></header>
        <input autoFocus value={history.search} onChange={(e) => history.onSearch(e.target.value)} placeholder="搜索你的聊天" aria-label="搜索你的聊天" />
        <div>{items.map((item) => <button disabled={history.busy} key={item.id} onClick={() => select(item.id)}>{item.title || '新对话'}</button>)}{!items.length && <p>没有找到匹配的聊天</p>}</div>
      </dialog>
    </main>
  </div>;
}

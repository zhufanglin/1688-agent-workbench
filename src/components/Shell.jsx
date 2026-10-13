import React, { useEffect, useState } from 'react';
import {
  ArrowRight, Bell, Bot, ClipboardCheck, Factory, FolderClosed, HelpCircle,
  LayoutDashboard, LogOut, Menu, ShieldAlert, ShieldCheck, ShoppingCart, X,
} from 'lucide-react';
import { useApp } from '../state/AppState';
import { apiClient } from '../services/apiClient';
import { sections, sectionFor } from '../data/navigation';
import { Settings } from 'lucide-react';
import '../workbench-density.css';

const sectionIcons = { creation: Bot, studio: Factory, products: ClipboardCheck, sourcing: ShoppingCart, tasks: LayoutDashboard, files: FolderClosed, settings: Settings };

export function Shell({ route, children, sessionUser, onLogout }) {
  const { profile } = useApp();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [pendingItems, setPendingItems] = useState([]);
  const [notifOpen, setNotifOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const notifRef = React.useRef(null);
  const pendingCount = pendingItems.length;
  const currentSection = sectionFor(route);

  // 侧栏底部展示的当前用户（后端只回 display_name / role）
  const displayName = sessionUser?.display_name || profile?.displayName || '内部用户';
  const displayRole = sessionUser?.role || profile?.role || '业务管理员';
  const initial = (displayName.trim()[0] || 'A').toUpperCase();

  useEffect(() => setMobileOpen(false), [route]);
  // 换页时收起临时浮层，避免停留在旧页面的弹层
  useEffect(() => { setNotifOpen(false); }, [route]);
  useEffect(() => {
    const mobileQuery = window.matchMedia('(max-width: 860px)');
    const closeWhenEnteringMobile = (event) => { if (event.matches) setMobileOpen(false); };
    if (mobileQuery.matches) setMobileOpen(false);
    mobileQuery.addEventListener?.('change', closeWhenEnteringMobile);
    return () => mobileQuery.removeEventListener?.('change', closeWhenEnteringMobile);
  }, []);
  useEffect(() => {
    let active = true;
    apiClient.listConfirmations('pending')
      .then((items) => { if (active && Array.isArray(items)) setPendingItems(items); })
      .catch(() => { if (active) setPendingItems([]); });
    return () => { active = false; };
  }, [route]);
  // 通知浮层：点外部、按 Esc 关闭
  useEffect(() => {
    if (!notifOpen) return undefined;
    const onDown = (event) => { if (notifRef.current && !notifRef.current.contains(event.target)) setNotifOpen(false); };
    const onKey = (event) => { if (event.key === 'Escape') setNotifOpen(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [notifOpen]);
  // 帮助抽屉：按 Esc 关闭
  useEffect(() => {
    if (!helpOpen) return undefined;
    const onKey = (event) => { if (event.key === 'Escape') setHelpOpen(false); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [helpOpen]);

  // 电商创作台已并进工作台 —— 不再跳到 127.0.0.1:8142。
  // 那一跳原来是**写死的绝对地址**：客户点了打的是他自己的电脑，跟服务器无关。
  const navigate = (path) => { window.location.hash = path; };
  return (
    <div className="app-shell is-collapsed" data-od-id="app-shell">
      <aside className={`sidebar ${mobileOpen ? 'is-open' : ''}`} data-od-id="primary-sidebar">
        <div className="brand" data-od-id="brand-block">
          <div className="brand-mark" aria-hidden="true">A</div>
          <div className="brand-copy">
            <strong>1688 专项 Agent</strong>
            <span>业务执行工作台</span>
          </div>
          <button className="icon-button mobile-only" onClick={() => setMobileOpen(false)} aria-label="关闭导航"><X size={19} /></button>
        </div>

        <nav className="nav-groups compact-navigation" aria-label="主要导航">
          {sections.map(item => {
            const Icon = sectionIcons[item.id];
            const active = currentSection?.id === item.id;
            return <button key={item.id} className={`nav-item ${active ? 'active' : ''} ${item.id === 'settings' ? 'nav-settings' : ''}`}
              onClick={() => navigate(item.path)} aria-current={active ? 'page' : undefined} title={item.label} data-od-id={`nav-${item.id}`}>
              <Icon size={18} strokeWidth={1.9}/><span>{item.label}</span>
              {item.id === 'tasks' && pendingCount > 0 ? <span className="nav-badge" aria-label={`${pendingCount} 项待确认`}>{pendingCount}</span> : null}
            </button>;
          })}
        </nav>

        <div className="sidebar-note" data-od-id="human-safety-note">
          <ShieldCheck size={18} />
          <div><strong>人工确认保护已开启</strong><span>外部提交与付费动作不会自动执行</span></div>
        </div>

        <div className="sidebar-user" data-od-id="sidebar-user">
          <span className="avatar" aria-hidden="true">{initial}</span>
          <div><strong>{displayName}</strong><span>{displayRole}</span></div>
          <button className="sidebar-logout" onClick={onLogout} aria-label="退出登录" title="退出登录"><LogOut size={17} /></button>
        </div>

      </aside>
      <div className={`sidebar-scrim ${mobileOpen ? 'is-visible' : ''}`} onClick={() => setMobileOpen(false)} />

      <section className="workspace">
        <header className="topbar" data-od-id="topbar">
          <div className="topbar-left">
            <button className="icon-button mobile-only" onClick={() => setMobileOpen(true)} aria-label="打开导航"><Menu size={20} /></button>
          </div>
          <div className="topbar-actions">
            <button className="icon-button" aria-label="帮助" aria-expanded={helpOpen} onClick={() => setHelpOpen(true)}><HelpCircle size={19} /></button>
            <div className="topbar-popover" ref={notifRef}>
              <button className={`icon-button notification-button${notifOpen ? ' is-active' : ''}`}
                aria-label={pendingCount > 0 ? `通知，${pendingCount} 项待确认` : '通知'} aria-expanded={notifOpen}
                onClick={() => setNotifOpen((open) => !open)}>
                <Bell size={19} />
                {pendingCount > 0 ? <span className="notification-count">{pendingCount > 99 ? '99+' : pendingCount}</span> : null}
              </button>
              {notifOpen ? <div className="topbar-popover-panel" role="dialog" aria-label="待确认通知">
                <div className="topbar-popover-head">
                  <strong>待确认</strong>
                  <span>{pendingCount > 0 ? `${pendingCount} 项待你决定` : '暂无待办'}</span>
                </div>
                {pendingCount > 0 ? <ul className="notification-list">
                  {pendingItems.slice(0, 6).map((item) => <li key={item.id}>
                    <a href="#/confirmations" onClick={() => setNotifOpen(false)}>
                      <span className="notification-tag">{item.action_type || '待确认动作'}</span>
                      <strong>{item.summary || item.task_id}</strong>
                      <small>{item.task_id}{item.risk_level ? ` · ${item.risk_level} 风险` : ''}</small>
                    </a>
                  </li>)}
                </ul> : <p className="notification-empty">新的高风险动作会自动出现在这里，需要你明确批准后系统才会执行。</p>}
                <a className="notification-more" href="#/confirmations" onClick={() => setNotifOpen(false)}>前往确认中心 <ArrowRight size={14} /></a>
              </div> : null}
            </div>
          </div>
        </header>
        <div className={`workspace-scroll${route === '/agent' || route === '/creative-studio' ? ' is-bleed-route' : ''}`}>
          {currentSection?.tabs.length > 1 && <nav className="section-navigation" aria-label={`${currentSection.label}功能切换`}>
            {currentSection.tabs.map(([path,label]) => <a key={path} href={'#'+path} aria-current={route === path ? 'page' : undefined}>
              {label}{path === '/confirmations' && pendingCount > 0 ? ` (${pendingCount})` : ''}
            </a>)}
          </nav>}
          {children}
        </div>
      </section>

      {helpOpen ? <>
        <div className="help-scrim" onClick={() => setHelpOpen(false)} />
        <aside className="help-drawer" role="dialog" aria-modal="true" aria-label="使用指南" data-od-id="help-drawer">
          <header>
            <div><strong>使用指南</strong><span>三分钟看懂这套工作台怎么用</span></div>
            <button className="icon-button" onClick={() => setHelpOpen(false)} aria-label="关闭帮助"><X size={18} /></button>
          </header>
          <div className="help-drawer-body">
            <section>
              <h4>上架六步流程</h4>
              <p>在「商品与上架」或 Agent 对话里发起上架，跟着这六步走，每一步都会给出明确的下一步按钮：</p>
              <ol className="help-steps">
                <li><b>传资料</b>：上传图片与商品信息，系统先做校验。</li>
                <li><b>申请</b>：提交执行申请，生成一张确认单。</li>
                <li><b>批准</b>：由你在确认中心明确批准后才会继续。</li>
                <li><b>写草稿</b>：执行器把内容写进 1688 草稿。</li>
                <li><b>补三项</b>：补齐平台必填、但资料里没有的项。</li>
                <li><b>发布</b>：最后一步必须人工在 1688 后台完成。</li>
              </ol>
            </section>
            <section>
              <h4><ShieldAlert size={15} /> 人工确认保护</h4>
              <p>保存、提交、发布、联系供应商、采购、充值等会改动店铺或产生费用的动作<strong>不会自动执行</strong>。它们会先生成确认单，等你明确批准后系统才继续，每一次批准都会记入操作日志。</p>
            </section>
            <section>
              <h4>常见问题</h4>
              <dl className="help-faq">
                <div><dt>铃铛里的数字是什么？</dt><dd>是当前「待确认」的单据数量，点开可以直接去处理。</dd></div>
                <div><dt>侧栏为什么只剩图标？</dt><dd>桌面端侧栏默认收起省地方，鼠标移上去会临时浮出展开，不占内容宽度。</dd></div>
                <div><dt>批准后页面跳走了？</dt><dd>批准成功会给你一个回到上架工作台的入口，跟着提示继续下一步即可。</dd></div>
                <div><dt>找不到某个功能？</dt><dd>主功能都在左侧导航里；Agent 对话可以完成整条上架流程。</dd></div>
              </dl>
            </section>
          </div>
        </aside>
      </> : null}
    </div>
  );
}

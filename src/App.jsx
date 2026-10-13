import React, { useEffect, useState } from 'react';
import { Shell } from './components/Shell';
import { ToastStack } from './components/UI';
import Dashboard from './pages/Dashboard';
import CreateTask from './pages/CreateTask';
import ListingPreparation from './pages/ListingPreparation';
import Collector from './pages/Collector';
import TaskDetail from './pages/TaskDetail';
import Confirmations from './pages/Confirmations';
import FilesCenter from './pages/FilesCenter';
import AuditLog from './pages/AuditLog';
import UsageDashboard from './pages/UsageDashboard';
import Login from './pages/Login';
import AgentChat from './pages/AgentChat';
import CreativeStudio from './pages/CreativeStudio';
import { apiClient } from './services/apiClient';

const routes = {
  '/creative-studio': CreativeStudio,
  '/dashboard': Dashboard,
  '/agent': AgentChat,
  '/create': CreateTask,
  '/listing': ListingPreparation,
  '/collector': Collector,
  '/tasks': TaskDetail,
  '/confirmations': Confirmations,
  '/files': FilesCenter,
  '/audit': AuditLog,
  '/usage': UsageDashboard,
};

// 旧地址重定向入表（阶段1下线的演示页 + 两个历史别名），不再散落 if 判断。
export const REDIRECTS = {
  '/templates': '/dashboard',
  '/connections': '/usage',
  '/detail-pages': '/agent',
  '/manufacturing': '/listing',
  '/sourcing': '/collector',
};

export const resolveRoute = (hash = '') => {
  const path = hash.replace('#', '').split('?')[0] || '/dashboard';
  if (REDIRECTS[path]) return REDIRECTS[path];
  return routes[path] ? path : '/dashboard';
};

const getRoute = () => resolveRoute(window.location.hash);

/**
 * 阶段2（2026-10-08）：页面保活路由。
 * - 删掉了 pageKey 强制 remount：切页不再销毁重建页面组件，运营的筛选/勾选/滚动位置得以保留。
 * - 「visited」集合实现惰性保活：页面第一次访问才挂载，之后只在可见性之间切换（hidden），
 *   不会在登录时一次性挂载全部页面、也不会对着后端齐发请求。
 * - 切页时广播 `workbench:page-active`，数据页（看板/确认/任务/素材）监听它在重新可见时刷新，
 *   避免保活带来的旧数据。
 * 阶段3（2026-10-08）：导航统一。/agent 与 /creative-studio 也收进 Shell（全宽变体，
 * 侧栏与顶栏常在），不再是盖住整个界面的浮层；全系统只有一个 Agent 工作台实例。
 */
export default function App() {
  const [route, setRoute] = useState(getRoute);
  const [visited, setVisited] = useState(() => new Set([getRoute()]));
  const [session, setSession] = useState(null);
  const [checkingSession, setCheckingSession] = useState(true);

  useEffect(() => {
    if (!window.location.hash) window.location.hash = '/dashboard';
    const onHash = () => {
      const next = getRoute();
      setRoute(next);
      setVisited((current) => (current.has(next) ? current : new Set(current).add(next)));
      window.dispatchEvent(new CustomEvent('workbench:page-active', { detail: { route: next } }));
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    let active = true;
    apiClient.getSession()
      .then((value) => { if (active) setSession(value); })
      .catch(() => { if (active) setSession(null); })
      .finally(() => { if (active) setCheckingSession(false); });
    return () => { active = false; };
  }, []);

  if (checkingSession) return <main className="session-loading"><span className="brand-mark">A</span><p>正在恢复内部会话…</p></main>;
  if (!session?.authenticated) return <Login onAuthenticated={setSession} />;

  return (
    <>
      <Shell route={route} sessionUser={session.user} onLogout={async () => { await apiClient.logout(); setSession(null); }}>
        {[...visited].filter((r) => routes[r]).map((r) => {
          const Page = routes[r];
          const bleed = r === '/agent' ? ' agent-page-route' : r === '/creative-studio' ? ' studio-page-route' : '';
          return (
            <main key={r} className={`page-enter${bleed}`} data-od-id="active-page" hidden={route !== r}>
              <Page sessionUser={session.user} />
            </main>
          );
        })}
      </Shell>
      <ToastStack />
    </>
  );
}

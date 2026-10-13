import React, { createContext, useContext, useMemo, useState } from 'react';

const AppContext = createContext(null);
const safeParse = (value, fallback) => {
  try { return value ? JSON.parse(value) : fallback; } catch { return fallback; }
};

const readStored = (key, fallback) => safeParse(localStorage.getItem(key), fallback);

// 2026-10-08（阶段1 真/演分离）：原先这里还播种了一整套 mock 任务/确认单/文件/上架批次
// （localStorage 持久化，会"批准"不存在的确认单）。演示页已下线，这套假状态随之摘除。
// 现在只保留跨页共享的真实 UI 状态：侧栏折叠、场景文案、用户信息、全局 toast。
export function AppProvider({ children }) {
  const [scene, setScene] = useState(() => localStorage.getItem('workbench-scene') || 'manufacturing');
  const [profile] = useState(() => readStored('workbench-profile', { displayName: 'Ziho', role: '业务管理员' }));
  const [toasts, setToasts] = useState([]);

  const switchScene = (next) => {
    setScene(next);
    localStorage.setItem('workbench-scene', next);
  };

  const toast = (message, tone = 'success') => {
    const id = Date.now() + Math.random();
    setToasts((items) => [...items, { id, message, tone }]);
    window.setTimeout(() => setToasts((items) => items.filter((item) => item.id !== id)), 3200);
  };

  const value = useMemo(() => ({
    scene, switchScene, profile, toasts, toast,
  }), [scene, profile, toasts]);

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export const useApp = () => useContext(AppContext);

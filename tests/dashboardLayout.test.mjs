import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';

test('首页展示 Agent 入口卡片而不是完整聊天工作台', async () => {
  globalThis.localStorage = {
    getItem: () => null,
    setItem: () => {},
  };
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const [{ default: Dashboard }, { AppProvider }] = await Promise.all([
      vite.ssrLoadModule('/src/pages/Dashboard.jsx'),
      vite.ssrLoadModule('/src/state/AppState.jsx'),
    ]);
    const html = renderToStaticMarkup(
      React.createElement(AppProvider, null,
        React.createElement(Dashboard, { sessionUser: { display_name: '试用用户' } }),
      ),
    );
    assert.match(html, /data-od-id="agent-entry-card"/);
    assert.match(html, /进入 Agent 工作台/);
    assert.doesNotMatch(html, /data-od-id="agent-workbench"/);
    assert.match(html, /data-od-id="dashboard-overview-card"/);
  } finally {
    await vite.close();
    delete globalThis.localStorage;
  }
});

test('应用能够解析独立 Agent 页面路由', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const appModule = await vite.ssrLoadModule('/src/App.jsx');
    assert.equal(typeof appModule.resolveRoute, 'function');
    assert.equal(appModule.resolveRoute('#/agent'), '/agent');
  } finally {
    await vite.close();
  }
});

test('Agent 输入区保留添加资料与语音入口且不再显示受控访问标签', async () => {
  globalThis.localStorage = {
    getItem: () => null,
    setItem: () => {},
  };
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const [{ AgentWorkbench }] = await Promise.all([
      vite.ssrLoadModule('/src/components/agent/AgentWorkbench.jsx'),
    ]);
    const html = renderToStaticMarkup(React.createElement(AgentWorkbench));

    assert.match(html, /data-od-id="agent-composer"/);
    assert.match(html, /data-od-id="agent-conversation-scroll"/);
    assert.match(html, /aria-label="给 Agent 发送消息"/);
    assert.doesNotMatch(html, /受控访问/);
    assert.match(html, /aria-label="添加资料"/);
    assert.match(html, /aria-label="选择对话模型"/);
    assert.match(html, /aria-label="选择推理强度"/);
    assert.match(html, /data-od-id="model-menu-trigger"/);
    assert.match(html, /aria-haspopup="listbox"/);
    assert.doesNotMatch(html, /<select/);
    assert.match(html, /aria-label="开始语音输入"/);
    assert.match(html, /class="ai-sidebar"/);
    assert.match(html, /搜索聊天/);
    assert.doesNotMatch(html, /conversation-history-drawer/);
    assert.ok(html.indexOf('ai-sidebar') < html.indexOf('agent-workbench-main'));
  } finally {
    await vite.close();
    delete globalThis.localStorage;
  }
});

test('历史对话条目提供独立的删除按钮，未配置删除回调则不渲染', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { ConversationHistoryPanel } = await vite.ssrLoadModule('/src/components/agent/ConversationHistoryPanel.jsx');
    const shared = {
      activeId: 'c1',
      search: '',
      onSearch: () => {},
      onSelect: () => {},
      onNew: () => {},
      busy: false,
    };
    const conversations = [
      { id: 'c1', title: '预算整理', updated_at: '2026-09-04T09:00:00Z', pending_confirmation_count: 0, last_message_preview: '先列预算' },
      { id: 'c2', title: '供应商比价', updated_at: '2026-09-03T18:30:00Z', pending_confirmation_count: 1, last_message_preview: '看看结果' },
    ];

    const html = renderToStaticMarkup(React.createElement(ConversationHistoryPanel, {
      ...shared,
      conversations,
      onDelete: () => {},
    }));
    assert.equal((html.match(/class="conversation-history-delete"/g) || []).length, 2);
    assert.match(html, /aria-label="删除对话“预算整理”"/);
    assert.match(html, /aria-label="删除对话“供应商比价”"/);
    assert.match(html, /class="conversation-history-delete"[^>]*><svg/);

    const withoutDelete = renderToStaticMarkup(React.createElement(ConversationHistoryPanel, {
      ...shared,
      conversations,
    }));
    assert.doesNotMatch(withoutDelete, /conversation-history-delete/);
  } finally {
    await vite.close();
  }
});

test('Agent 空状态移除左侧装饰图标并将提示内容组成居中区域', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { MessageTimeline } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const html = renderToStaticMarkup(
      React.createElement(MessageTimeline, {
        messages: [],
        loading: false,
        sending: false,
        onStarter: () => {},
      }),
    );

    assert.match(html, /class="agent-empty-content"/);
    assert.match(html, /告诉 Agent 你想完成什么/);
    assert.doesNotMatch(html, /agent-empty-icon/);
  } finally {
    await vite.close();
  }
});

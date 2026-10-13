import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';

test('历史会话能够按标题和最近消息搜索，并按日期分组', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { filterConversations, groupConversations } = await vite.ssrLoadModule('/src/data/conversationHistory.js');
    const now = new Date('2026-09-02T12:00:00+08:00');
    const conversations = [
      { id: 'today', title: '整理保温杯资料', last_message_preview: '生成上架字段', updated_at: '2026-09-02T02:00:00Z' },
      { id: 'yesterday', title: '供应商比较', last_message_preview: '三家工厂报价', updated_at: '2026-09-01T03:00:00Z' },
      { id: 'earlier', title: '采购清单', last_message_preview: '办公用品', updated_at: '2026-08-28T03:00:00Z' },
    ];

    assert.deepEqual(filterConversations(conversations, '上架').map((item) => item.id), ['today']);
    assert.deepEqual(groupConversations(conversations, now).map((group) => [group.label, group.items.map((item) => item.id)]), [
      ['今天', ['today']],
      ['昨天', ['yesterday']],
      ['更早', ['earlier']],
    ]);
  } finally {
    await vite.close();
  }
});

test('历史栏在显眼位置提供新建、搜索、待确认和当前会话状态', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { ConversationHistoryPanel } = await vite.ssrLoadModule('/src/components/agent/ConversationHistoryPanel.jsx');
    const html = renderToStaticMarkup(React.createElement(ConversationHistoryPanel, {
      conversations: [{
        id: 'c1',
        title: '比较三家供应商',
        last_message_preview: '已整理报价差异',
        pending_confirmation_count: 2,
        updated_at: new Date().toISOString(),
      }],
      activeId: 'c1',
      search: '',
      onSearch: () => {},
      onSelect: () => {},
      onNew: () => {},
      busy: false,
    }));

    assert.match(html, /data-od-id="conversation-history"/);
    assert.match(html, /新建对话/);
    assert.match(html, /aria-label="搜索历史对话"/);
    assert.match(html, /待确认 2/);
    assert.match(html, /aria-current="true"/);
  } finally {
    await vite.close();
  }
});

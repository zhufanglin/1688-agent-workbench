import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { build } from 'vite';
import { createServer } from './support/viteSsr.mjs';
import { createRequire } from 'node:module';

const cardTypes = ['status', 'question', 'result', 'confirmation', 'error', 'handoff'];

test('historical memory lookup remains plain text without retired source panel', async () => {
  const bundle = await build({build:{ssr:'src/components/agent/MessageTimeline.jsx',write:false,sourcemap:false,rollupOptions:{output:{format:'cjs'}}}});
  const module = {exports:{}};
  new Function('require','module','exports',bundle.output.find(item=>item.type==='chunk').code)(createRequire(import.meta.url),module,module.exports);
    const { MessageTimeline } = module.exports;
    const html = renderToStaticMarkup(React.createElement(MessageTimeline, {
      messages: [{id:'lookup',role:'assistant',content:{type:'memory_query',text:'材质：316不锈钢',memory_sources:[{id:'m',subject:'晨曦杯',version:2,source:'人工录入'}]}}],
      loading:false,sending:false,onStarter:()=>{},
    }));
    assert.match(html,/316不锈钢/);
    assert.doesNotMatch(html,/人工录入|本次查到的经营记忆/);
    assert.doesNotMatch(html,/data-agent-card-type=/);
});

test('Agent timeline renders only the six safe structured card types as text', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { MessageTimeline } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const messages = cardTypes.map((type) => ({
      id: type,
      role: 'assistant',
      content: { type, text: `<strong>${type}</strong>` },
    }));
    const html = renderToStaticMarkup(React.createElement(MessageTimeline, {
      messages,
      loading: false,
      sending: false,
      onStarter: () => {},
    }));

    for (const type of cardTypes) assert.match(html, new RegExp(`data-agent-card-type="${type}"`));
    assert.match(html, /&lt;strong&gt;status&lt;\/strong&gt;/);
    assert.doesNotMatch(html, /<strong>status<\/strong>/);
  } finally {
    await vite.close();
  }
});

test('Agent timeline falls back to escaped text for an unknown structured type', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { MessageTimeline } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const html = renderToStaticMarkup(React.createElement(MessageTimeline, {
      messages: [{ id: 'unknown', role: 'assistant', content: { type: 'unsafe_html', text: '<img src=x onerror=alert(1)>' } }],
      loading: false,
      sending: false,
      onStarter: () => {},
    }));

    assert.match(html, /data-agent-card-type="fallback"/);
    assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
    assert.doesNotMatch(html, /<img src=x/);
  } finally {
    await vite.close();
  }
});

test('ordinary Agent chat renders as a plain bubble without a missing-input card', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { MessageTimeline } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const html = renderToStaticMarkup(React.createElement(MessageTimeline, {
      messages: [{ id: 'chat', role: 'assistant', content: { type: 'chat', text: '你好，今天想聊点什么？' } }],
      loading: false,
      sending: false,
      onStarter: () => {},
    }));

    assert.match(html, /你好，今天想聊点什么？/);
    assert.doesNotMatch(html, /需要你的输入/);
    assert.doesNotMatch(html, /data-agent-card-type=/);
  } finally {
    await vite.close();
  }
});

test('formatMessageTime 展示当天时刻与跨天/跨年完整时间', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { formatMessageTime } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const now = new Date(2026, 8, 4, 15, 0, 0); // 2026-09-04 15:00
    assert.equal(formatMessageTime('2026-09-04T10:22:00', now), '10:22');
    assert.equal(formatMessageTime('2026-08-30T09:05:00', now), '8月30日 09:05');
    assert.equal(formatMessageTime('2025-12-31T23:59:00', now), '2025-12-31 23:59');
    assert.equal(formatMessageTime('not-a-date', now), '');
  } finally {
    await vite.close();
  }
});

test('Agent timeline 在每条消息下方渲染具体时间', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { MessageTimeline } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const html = renderToStaticMarkup(React.createElement(MessageTimeline, {
      messages: [{
        id: 'm1',
        role: 'user',
        created_at: '2024-03-05T09:41:00',
        content: { text: '你好' },
      }, {
        id: 'm2',
        role: 'assistant',
        created_at: '2024-03-05T09:41:33',
        content: { text: '有什么可以帮你？' },
      }],
      loading: false,
      sending: false,
      onStarter: () => {},
    }));

    assert.equal((html.match(/class="agent-message-time"/g) || []).length, 2);
    assert.match(html, /dateTime="2024-03-05T09:41:00"/);
    assert.match(html, /dateTime="2024-03-05T09:41:33"/);
    assert.match(html, />2024-03-05 09:41<\/time>/);
  } finally {
    await vite.close();
  }
});

test('Agent asset board without images exposes no generation or adoption action', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { ImageAssetBoard } = await vite.ssrLoadModule('/src/components/agent/ImageAssetBoard.jsx');
    const html = renderToStaticMarkup(React.createElement(ImageAssetBoard, {
      taskId: 'task-asset',
      plan: { main_images: [{ slot_key: 'main-1', purpose: '主图', prompt_brief: '保温杯主图' }] },
    }));

    assert.match(html, /class="agent-image-empty"/);
    assert.doesNotMatch(html, /生成一个新版本/);
    assert.doesNotMatch(html, /采用此版本/);
  } finally {
    await vite.close();
  }
});

test('Agent API-shaped structured asset-plan history renders the image board', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const state = await vite.ssrLoadModule('/src/data/agentConversationState.js');
    const { ImageAssetBoard } = await vite.ssrLoadModule('/src/components/agent/ImageAssetBoard.jsx');
    const asset = state.assetPlanFromAgentMessages([{
      id: 'plan-history',
      role: 'assistant',
      content: {
        type: 'confirmation',
        task_id: 'task-plan',
        structured: {
          asset_plan: {
            main_images: [{ slot_key: 'main-1', category: 'main_images', purpose: '保温杯主图', source_strategy: 'generate', prompt_brief: '白底保温杯' }],
            detail_images: [],
            sku_images: [],
          },
        },
      },
    }]);
    const html = renderToStaticMarkup(React.createElement(ImageAssetBoard, asset));

    assert.match(html, /商品素材看板/);
    assert.match(html, /保温杯主图/);
    assert.match(html, /白底保温杯/);
  } finally {
    await vite.close();
  }
});

test('only the latest historical copy of a pending confirmation renders live actions', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { MessageTimeline } = await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
    const pending = { id: 'confirmation-repeat', action_type: 'generate_paid_assets', version: 1, summary: '生成素材', status: 'pending' };
    const html = renderToStaticMarkup(React.createElement(MessageTimeline, {
      messages: [
        { id: 'old-copy', role: 'assistant', content: { type: 'confirmation', text: '旧确认', confirmation: pending } },
        { id: 'latest-copy', role: 'assistant', content: { type: 'confirmation', text: '当前确认', confirmation: pending } },
      ],
      loading: false,
      sending: false,
      onStarter: () => {},
      pendingConfirmation: pending,
      onApprove: () => {},
      onModify: () => {},
      onReject: () => {},
    }));

    assert.equal((html.match(/批准并继续/g) || []).length, 1);
    assert.equal((html.match(/data-agent-live-confirmation="true"/g) || []).length, 1);
  } finally {
    await vite.close();
  }
});

test('approval keeps a visible semantic label and mobile-safe class', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { ConfirmationCard } = await vite.ssrLoadModule('/src/components/agent/ConfirmationCard.jsx');
    const html = renderToStaticMarkup(React.createElement(ConfirmationCard, {
      confirmation: { id: 'confirmation-mobile', action_type: 'generate_paid_assets', version: 1, summary: '生成一张主图' },
      onApprove: () => {}, onModify: () => {}, onReject: () => {},
    }));

    assert.match(html, /class="[^"]*agent-confirmation-approve[^"]*"/);
    assert.match(html, />批准并继续<\/button>/);
  } finally {
    await vite.close();
  }
});

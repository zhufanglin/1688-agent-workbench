import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';

test('material board shows loaded design skill without claiming generation or approval', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
  try {
    const { ImageAssetBoard } = await vite.ssrLoadModule('/src/components/agent/ImageAssetBoard.jsx');
    const slot = { slot_key: 'detail-1', purpose: '材质说明', source_strategy: 'generate', prompt_brief: '仅使用已确认的商品信息', target_aspect_ratio: '3:4', visual_skill: { name: 'xinghe-ecommerce-detail-ark', version: '1.0.0', content_sha256: 'a'.repeat(64) } };
    const render = (item) => renderToStaticMarkup(React.createElement(ImageAssetBoard, { taskId: 'task-1', plan: { detail_images: [item] } }));
    const html = render(slot);
    assert.match(html, /国内详情图/);
    assert.match(html, /1\.0\.0/);
    assert.match(html, /3:4/);
    assert.match(html, /待适配/);
    assert.doesNotMatch(html, /已生成|已批准|<img /);
    assert.doesNotMatch(render({ ...slot, visual_skill: undefined }), /设计技能/);
    assert.doesNotMatch(render({ ...slot, visual_skill: { name: 'unknown-tool', version: {} } }), /设计技能/);
    const main = render({ ...slot, target_aspect_ratio: '1:1', visual_skill: { ...slot.visual_skill, name: 'xinghe-ecommerce-creative-image-ark' } });
    assert.match(main, /创意主图/);
    assert.doesNotMatch(main, /尺寸待适配/);
  } finally {
    await vite.close();
  }
});

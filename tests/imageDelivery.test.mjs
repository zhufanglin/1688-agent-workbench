import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';
import { assetPlanFromAgentMessages, currentTaskFromDetail } from '../src/data/agentConversationState.js';

test('reloaded task state uses current persisted steps, not an old approval message', () => {
  const task = currentTaskFromDetail({ id: 't1', status: 'needs_attention', skill_name: 'product_asset_workflow', input: { agent_state: { steps: [{ status: 'possibly_billed' }] } }, error: { code: 'image_possibly_billed', message: 'private provider detail' } });
  assert.equal(task.status, 'needs_attention');
  assert.equal(task.state.steps[0].status, 'possibly_billed');
  assert.equal(task.workflow_key, 'product_asset_workflow');
  assert.doesNotMatch(JSON.stringify(task), /private provider detail/);
});

test('image results remain accessible after a later ordinary chat message', () => {
  const plan = { main_images: [{ slot_key: 'main-1' }] };
  const result = assetPlanFromAgentMessages([
    { role: 'assistant', content: { type: 'result', task_id: 't1', structured: { asset_plan: plan } } },
    { role: 'assistant', content: { type: 'chat', text: '你好' } },
  ]);
  assert.deepEqual(result, { taskId: 't1', plan });
});

test('paid-result uncertainty hides retry, while explicit rate-limit recovery warns of a new request', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { AgentTaskRecovery } = await vite.ssrLoadModule('/src/components/agent/RunProgressCard.jsx');
    const task = { id: 't1', status: 'needs_attention', state: { steps: [{ skill_name: 'product_image_generate', status: 'possibly_billed' }] } };
    const uncertain = renderToStaticMarkup(React.createElement(AgentTaskRecovery, { task }));
    assert.match(uncertain, /核对费用/);
    assert.doesNotMatch(uncertain, /<button/);
    const retry = renderToStaticMarkup(React.createElement(AgentTaskRecovery, { task: { ...task, state: { steps: [{ skill_name: 'product_image_generate', status: 'failed_retryable' }] } } }));
    assert.match(retry, /手动重试/);
    assert.match(retry, /可能产生费用/);
  } finally { await vite.close(); }
});

test('progress explains step counts instead of pretending to measure image generation', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { AgentRunProgress } = await vite.ssrLoadModule('/src/components/agent/RunProgressCard.jsx');
    const html = renderToStaticMarkup(React.createElement(AgentRunProgress, { task: { status: 'running', state: { step_count: 2, steps: [{ status: 'completed' }, { status: 'running', skill_name: 'product_image_generate' }] } } }));
    assert.match(html, /已完成 1\/2 步/);
    assert.match(html, /不代表图片生成百分比/);
  } finally { await vite.close(); }
});

test('image version offers preview/download only for available files', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' });
  try {
    const { ImageVersionCard } = await vite.ssrLoadModule('/src/components/agent/ImageAssetBoard.jsx');
    const item = { image_call_id: 'im1', file_url: '/api/files/f1/content', preview_url: '/api/files/f1/content?inline=true', status: 'completed', file_available: true, slot_key: 'main-1', version: 1 };
    const html = renderToStaticMarkup(React.createElement(ImageVersionCard, { item }));
    assert.match(html, /下载原图/);
    assert.match(html, /查看原图/);
    assert.match(html, /<img /);
    assert.match(html, /采用此版本/);
    assert.match(html, /拒绝此版本/);
    const missing = renderToStaticMarkup(React.createElement(ImageVersionCard, { item: { ...item, file_available: false } }));
    assert.doesNotMatch(missing, /<img |下载原图/);
    assert.match(missing, /文件不可用/);
  } finally { await vite.close(); }
});

test('both message roles expose actions and only successful available images are shown', async()=>{
 const vite=await createServer({server:{middlewareMode:true,hmr:false},appType:'custom',optimizeDeps:{noDiscovery:true,include:[]}});
 try {
  const {MessageTimeline}=await vite.ssrLoadModule('/src/components/agent/MessageTimeline.jsx');
  const html=renderToStaticMarkup(React.createElement(MessageTimeline,{messages:[{id:'u',role:'user',content:{text:'需求'}},{id:'a',role:'assistant',content:{type:'result',task_id:'t',text:'结果'}}],images:[{image_call_id:'ok',task_id:'t',status:'completed',file_available:true,preview_url:'/ok.jpg',file_url:'/ok.jpg'},{image_call_id:'fail',task_id:'t',status:'failed',preview_url:'/fail.jpg'}],onEdit:()=>{},onDelete:()=>{}}));
  for(const label of ['复制消息','删除消息','重新编辑消息']) assert.equal(html.split(`aria-label="${label}"`).length-1,2);
  assert.match(html,/src="\/ok.jpg"/);assert.doesNotMatch(html,/src="\/fail.jpg"/);
 }finally{await vite.close();}
});

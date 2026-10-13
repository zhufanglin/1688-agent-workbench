import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';

test('Agent embedded toolbar keeps chat navigation without generation entry links', async()=>{
 // 阶段4「去壳」：竖侧栏移除，导航收进横向工具条；返回任务中心由主壳侧栏提供，
 // 不再在本组件里渲染（旧断言已随之更新，2026-10-10）。
 const vite=await createServer({server:{middlewareMode:true,hmr:false},appType:'custom'});
 try {
  const {WorkspaceFrame}=await vite.ssrLoadModule('/src/components/agent/WorkspaceFrame.jsx');
  const html=renderToStaticMarkup(React.createElement(WorkspaceFrame,{history:{conversations:[],search:''},view:'chat',onView:()=>{}}));
  assert.doesNotMatch(html,/电商创作台|生图模板|href="http:\/\/127.0.0.1:8142\/"|href="#\/templates"/);
  assert.match(html,/新聊天/);
  assert.match(html,/上架流程/);
  assert.match(html,/对话/);
  assert.doesNotMatch(html,/返回任务中心/);
 } finally {await vite.close();}
});

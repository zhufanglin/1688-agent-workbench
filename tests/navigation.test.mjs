import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';
import { sections, sectionFor } from '../src/data/navigation.js';

test('seven destinations keep all working routes reachable and account deferred',()=>{
 assert.deepEqual(sections.map(s=>s.label),['任务中心','Agent 协作','电商创作台','商品与上架','同行采集','素材库','设置']);
 assert.equal(sectionFor('/creative-studio').id,'studio');
 for (const route of ['/agent','/listing','/collector','/dashboard','/tasks','/confirmations','/create','/files','/usage','/audit']) assert.ok(sectionFor(route),route);
assert.equal(sectionFor('/manufacturing'),undefined);
assert.equal(sectionFor('/sourcing'),undefined);
 assert.equal(sectionFor('/detail-pages'),undefined);
 assert.equal(sectionFor('/connections'),undefined);
 assert.equal(sectionFor('/confirmations').id,'tasks');
});

test('shell renders seven primary buttons and contextual task tabs without account controls',async()=>{
 globalThis.localStorage={getItem:()=>null,setItem:()=>{}};
 const vite=await createServer({optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false,watch:null},appType:'custom'});
 try{
  const {Shell}=await vite.ssrLoadModule('/src/components/Shell.jsx');
  const {AppProvider}=await vite.ssrLoadModule('/src/state/AppState.jsx');
  const {resolveRoute}=await vite.ssrLoadModule('/src/App.jsx');
  const html=renderToStaticMarkup(React.createElement(AppProvider,null,React.createElement(Shell,{route:'/confirmations'},'content')));
  assert.equal((html.match(/data-od-id="nav-/g)||[]).length,7);
  assert.equal(resolveRoute('#/creative-studio'),'/creative-studio');
  assert.match(html,/任务中心功能切换/);
  assert.match(html,/href="#\/confirmations" aria-current="page"/);
  assert.doesNotMatch(html,/scene-switch|账号与店铺/); // 2026-10-13：登出入口是 10-12 有意加的功能，不再禁
  assert.equal(resolveRoute('#/connections'),'/usage');
  assert.equal(resolveRoute('#/manufacturing'),'/listing');
  assert.equal(resolveRoute('#/sourcing'),'/collector');
  assert.equal(resolveRoute('#/tasks?id=abc'),'/tasks');
 }finally{await vite.close();delete globalThis.localStorage;}
});

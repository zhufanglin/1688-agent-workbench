import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {build} from 'vite';
import {createRequire} from 'node:module';
async function load(path){
 const bundle=await build({build:{ssr:path,write:false,sourcemap:false,rollupOptions:{output:{format:'cjs'}}}});
 const mod={exports:{}};
 new Function('require','module','exports',bundle.output.find(item=>item.type==='chunk').code)(createRequire(import.meta.url),mod,mod.exports);
 return mod.exports;
}
test('workspace toolbar offers chat and listing flow but no business memory module',async()=>{
 // 2026-10-11：图像/资料库视图与搜索按钮下线，工具条只留 对话/上架流程（旧断言随之更新）。
 const {WorkspaceFrame}=await load('src/components/agent/WorkspaceFrame.jsx');
 const html=renderToStaticMarkup(React.createElement(WorkspaceFrame,{history:{conversations:[],search:''},view:'chat',onView:()=>{}},'chat'));
 assert.doesNotMatch(html,/经营记忆/); assert.match(html,/新聊天/);
 assert.match(html,/对话/); assert.match(html,/上架流程/);
 assert.doesNotMatch(html,/资料库/); assert.doesNotMatch(html,/图像/); assert.doesNotMatch(html,/搜索会话/); // 搜索按钮的 aria-label
});
test('historical memory candidate is text only without live controls or sources panel',async()=>{
 const {MessageTimeline}=await load('src/components/agent/MessageTimeline.jsx');
 const html=renderToStaticMarkup(React.createElement(MessageTimeline,{messages:[{id:'m',role:'assistant',content:{type:'memory_candidate',text:'历史资料',memory_id:'old',memory_sources:[{id:'s',subject:'杯',fields:{material:'316'},version:1,source:'旧'}]}}]}));
 assert.match(html,/历史资料/); assert.doesNotMatch(html,/确认保存记忆|待确认经营记忆|本次引用的经营记忆|memory-candidate/);
});

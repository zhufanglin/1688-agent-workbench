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
test('old detail URL falls back to Agent without rendering the editor',async()=>{
 const {resolveRoute}=await load('src/App.jsx');
 assert.equal(resolveRoute('#/detail-pages?page=old'),'/agent');
 assert.equal(resolveRoute('#/templates'),'/dashboard'); // 模板库已废弃（2026-10-10），旧地址重定向回任务中心
});
test('historical detail messages retain text but cannot restart removed workflow',async()=>{
 const {MessageTimeline}=await load('src/components/agent/MessageTimeline.jsx');
 const html=renderToStaticMarkup(React.createElement(MessageTimeline,{messages:[{id:'m',role:'assistant',content:{type:'detail_page',detail_page_id:'old',text:'历史制作记录'}}]}));
 assert.match(html,/历史制作记录/); assert.match(html,/已移除/); assert.match(html,/href="#\/files"/);
 assert.doesNotMatch(html,/确认并生成整张|打开详情编辑器|data-detail-page-id/);
});
test('empty chat no longer offers the removed five-screen module',async()=>{
 const {MessageTimeline}=await load('src/components/agent/MessageTimeline.jsx');
 const html=renderToStaticMarkup(React.createElement(MessageTimeline,{messages:[]}));
 assert.doesNotMatch(html,/五屏长图|京东商品详情长图|做一个京东电商商品详情长图/);
});

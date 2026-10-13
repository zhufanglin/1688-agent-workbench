import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {build} from 'vite';
import {createRequire} from 'node:module';
import {nativeJobActions,skillDisplayName,nativeJobImage} from '../src/data/chatSkillFlow.js';

test('only completed available images appear as generated results',()=>{
 const valid={status:'completed',file_available:true,file_url:'/api/files/test/content'};
 assert.equal(nativeJobImage({images:[valid]}),valid);
 for(const image of [{...valid,status:'failed'},{...valid,file_available:false},{...valid,file_url:null}])assert.equal(nativeJobImage({images:[image]}),undefined);
 assert.equal(nativeJobImage({images:[]}),undefined);
});

test('only a live pending confirmation enables approval; unknown outcomes stay locked',()=>{
 const pending={status:'waiting_confirmation',confirmation:{status:'pending',expires_at:'2099-01-01T00:00:00Z'}};
 assert.equal(nativeJobActions(pending).approve,true);
 for(const status of ['completed','failed','needs_attention','interrupted'])assert.equal(nativeJobActions({...pending,status}).approve,false);
 assert.equal(nativeJobActions({...pending,confirmation:{status:'rejected'}}).approve,false);
 assert.equal(nativeJobActions({...pending,confirmation:{status:'pending',expires_at:'2000-01-01T00:00:00Z'}}).approve,false);
 assert.equal(nativeJobActions(pending,true).approve,false);
 assert.equal(nativeJobActions({status:'queued',confirmation:{status:'approved'}}).dispatch,true);
 assert.equal(nativeJobActions({status:'queued',dispatch_started:true,confirmation:{status:'approved'}}).dispatch,false);
 assert.equal(skillDisplayName('xinghe-scene-image-generator-ark'),'星河场景图');
});

test('ambiguous visual requests render readable choices inside the conversation',async()=>{
 const bundle=await build({build:{ssr:'src/components/agent/MessageTimeline.jsx',write:false,sourcemap:false,rollupOptions:{output:{format:'cjs'}}}});
 const module={exports:{}};
 new Function('require','module','exports',bundle.output.find(item=>item.type==='chunk').code)(createRequire(import.meta.url),module,module.exports);
 const {MessageTimeline}=module.exports;
 const html=renderToStaticMarkup(React.createElement(MessageTimeline,{messages:[{id:'m',role:'assistant',content:{type:'chat',text:'请选择用途',visual_skill_options:[{label:'生活场景图',prompt:'做一张生活场景图'}]}}],onStarter:()=>{}}));
 assert.match(html,/选择图片用途/);assert.match(html,/>生活场景图<\/button>/);assert.doesNotMatch(html,/确认并生成/);
});

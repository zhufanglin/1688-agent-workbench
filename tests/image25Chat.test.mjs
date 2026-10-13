import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';

test('image2.5 card requires approval, locks unknown submissions, and displays saved candidates',async()=>{
 const vite=await createServer({server:{middlewareMode:true,hmr:false},appType:'custom'});
 try{
  const {Image25View}=await vite.ssrLoadModule('/src/components/agent/Image25Card.jsx');
  const job={status:'waiting_confirmation',approval:{image_model:'gpt-image-2.5',summary:'首次生成一张'},request:{size:'1024x1024',generation_mode:'reference'},attempts:[]};
  const render=props=>renderToStaticMarkup(React.createElement(Image25View,{job,text:'商品信息可选填',...props}));
  const generating=render({job:{...job,status:'generating'}});
  assert.match(generating,/role="progressbar"/);
  assert.match(generating,/aria-valuetext="正在生图"/);
  assert.match(generating,/整理需求/);assert.match(generating,/检查效果/);
  assert.doesNotMatch(generating,/aria-valuenow/);
  assert.match(render({job:{...job,status:'correcting',request:{max_iterations:3},attempts:[{file_id:'one'}]}}),/第 1\/3 轮修正/);
  assert.doesNotMatch(render(),/role="progressbar"/);
  assert.doesNotMatch(render({job:{...job,status:'needs_review'}}),/role="progressbar"/);
  assert.doesNotMatch(render({job:{...job,status:'generating'},error:'offline'}),/role="progressbar"/);
  assert.doesNotMatch(render(),/gpt-image-2.5/);assert.match(render(),/确认生成/);assert.doesNotMatch(render(),/<input|<textarea/);
  assert.match(render({uncertain:true}),/disabled=""[^>]*>确认生成/);
  const done=render({job:{...job,status:'needs_review',attempts:[{file_id:'f',preview_url:'/api/files/f/content?inline=true',download_url:'/api/files/f/content'}]}});
  assert.match(done,/<img src="\/api\/files\/f\/content/);assert.doesNotMatch(done,/下载此版本|核对后采用此图|确认生成/);
  const held=render({job:{...job,status:'needs_review',outcome_message:'修正版没有明确改善，已保留上一候选并停止。',result:{file_id:'f'},attempts:[{file_id:'f',quality:{passed:false}}]}});
  assert.match(held,/保留候选/);assert.match(held,/没有明确改善/);assert.doesNotMatch(held,/推荐版本/);
  assert.match(render({job:{...job,request:{generation_mode:'text'}}}),/概念素材/);
  const quality={matched_ids:['title'],fields:[{id:'title',expected:'商品标题'}],product_status:'consistent',layout_status:'consistent',issues:[],passed:true};
  const compared=render({job:{...job,status:'completed',result:{file_id:'better'},accepted_file_id:'better',plan:{art_direction:'自然光',copy:[{id:'title',text:'商品标题'}]},attempts:[{file_id:'first',quality:null},{file_id:'better',quality}]}});
  assert.equal((compared.match(/推荐版本/g)||[]).length,1);
  assert.match(compared,/版本 2/);assert.doesNotMatch(compared,/项匹配|OCR|查看画面规划|下载此版本|核对后采用/);
  assert.match(compared,/已采用/);
  assert.doesNotMatch(render({text:'内部模型调度',job:{...job,status:'completed',notice:'completed means needs_review'}}),/内部模型调度|needs_review|completed/);

 }finally{await vite.close();}
});

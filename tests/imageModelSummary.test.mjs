import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import { createServer } from './support/viteSsr.mjs';
test('image model summary uses actual configuration and never invents a selectable provider',async()=>{
 const vite=await createServer({server:{middlewareMode:true,hmr:false},appType:'custom'});
 try{
  const {ImageModelSummary}=await vite.ssrLoadModule('/src/components/agent/ImageModelSummary.jsx');
  const show=props=>renderToStaticMarkup(React.createElement(ImageModelSummary,props));
  const configured=show({configuration:{image_model:'configured-image-model',ready:true},size:'1440x3120'});
  assert.match(configured,/configured-image-model/);assert.match(configured,/1440x3120/);assert.doesNotMatch(configured,/豆包|<select|gpt-image-2.5/);
  assert.match(show({}),/正在读取/);
  assert.match(show({error:'network'}),/读取失败/);
  assert.match(show({configuration:{image_model:'test',ready:false}}),/配置未就绪/);
 }finally{await vite.close();}
});

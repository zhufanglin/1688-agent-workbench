import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {build} from 'vite';
import {createRequire} from 'node:module';

async function loadComponent(path) {
 const bundle=await build({logLevel:'error',build:{ssr:path,write:false,sourcemap:false,rollupOptions:{output:{format:'cjs'}}}});
 const module={exports:{}};
 new Function('require','module','exports',bundle.output.find(item=>item.type==='chunk').code)(createRequire(import.meta.url),module,module.exports);
 return module.exports;
}

test('size settings show actual pixels, custom controls, per-slot choices and safe approval', async()=>{
  const {ImageSizeFields,validateSizeChoices}=await loadComponent('src/components/agent/ImageSizePicker.jsx');
  const good={main_images:'2048x2048',detail_images:'1728x2304',sku_images:'2048x2048',slots:{'main-2':'2304x1728'}};
  assert.equal(validateSizeChoices(good),'');
  assert.match(validateSizeChoices({...good,main_images:'1024x1024'}),/像素/);
  const html=renderToStaticMarkup(React.createElement(ImageSizeFields,{value:good,onChange:()=>{}}));
  for(const label of ['主图','详情图','SKU','单张','2048','1728']) assert.ok(html.includes(label),label);
  const {ConfirmationCard}=await loadComponent('src/components/agent/ConfirmationCard.jsx');
  const approval=renderToStaticMarkup(React.createElement(ConfirmationCard,{confirmation:{action_type:'generate_paid_assets',version:1,summary:'生成图片',image_request:{size:'1728x2304',slot_key:'main-1',count:1}}}));
  assert.match(approval,/1728x2304/);
  assert.match(approval,/1 张/);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {build} from 'vite';
import {createRequire} from 'node:module';

test('timeline omits redundant information card but retains execution approval',async()=>{
 const bundle=await build({build:{ssr:'src/components/agent/MessageTimeline.jsx',write:false,sourcemap:false,rollupOptions:{output:{format:'cjs'}}}});
 const module={exports:{}};
 new Function('require','module','exports',bundle.output.find(item=>item.type==='chunk').code)(createRequire(import.meta.url),module,module.exports);
 const render=action=>{
  const confirmation={id:'c1',version:1,status:'pending',action_type:action,summary:'独立确认卡内容',missing_fields:action==='provide_information'?['容量']:[]};
  return renderToStaticMarkup(React.createElement(module.exports.MessageTimeline,{messages:[{id:'m1',role:'assistant',content:{type:'question',text:'请补充容量',confirmation}}],pendingConfirmation:confirmation}));
 };
 const information=render('provide_information');
 assert.match(information,/请补充容量/);
 assert.doesNotMatch(information,/独立确认卡内容/);
 assert.match(render('generate_product_image'),/独立确认卡内容/);
});

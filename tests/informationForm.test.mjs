import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {build} from 'vite';
import {createRequire} from 'node:module';

test('information form exposes missing fields, custom style and separate submission, never approval',async()=>{
 const bundle=await build({build:{ssr:'src/components/agent/InformationForm.jsx',write:false,sourcemap:false,rollupOptions:{output:{format:'cjs'}}}});
 const module={exports:{}};
 new Function('require','module','exports',bundle.output.find(x=>x.type==='chunk').code)(createRequire(import.meta.url),module,module.exports);
 const {InformationForm}=module.exports;
 const html=renderToStaticMarkup(React.createElement(InformationForm,{confirmation:{id:'c1',action_type:'provide_information',missing_fields:['capacity','style']},known:{capacity:'500ml'},onSubmit:()=>{}}));
 assert.match(html,/500ml/);assert.match(html,/白底简洁/);assert.match(html,/aria-label="补充任务信息"/);assert.doesNotMatch(html,/批准并继续/);
 assert.equal(renderToStaticMarkup(React.createElement(InformationForm,{confirmation:{id:'c2',action_type:'generate_image',missing_fields:[]}})),'');
});

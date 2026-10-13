import test from 'node:test';
import assert from 'node:assert/strict';
import {informationPrefill} from '../src/data/informationPrefill.js';
test('aliases prefill with attributed source but raw memory cannot supply SKU fields',()=>{
 const known={material:'316',attributes:{capacity:'750ml'},field_sources:{material:{kind:'memory',subject:'晨曦系列',version:3}},memory_sources:[{fields:{weight:'300g',color:'红色'}}]};
 assert.deepEqual(informationPrefill('材质',known),{value:'316',source:'历史任务资料'});
 assert.deepEqual(informationPrefill('容量',known),{value:'750ml',source:'当前任务资料'});
 assert.equal(informationPrefill('重量',known).value,'');
 assert.equal(informationPrefill('颜色',known).value,'');
});
test('top level current alias wins over nested older field',()=>{
 assert.equal(informationPrefill('画面风格',{画面风格:'工业风',attributes:{style:'白底'}}).value,'工业风');
});

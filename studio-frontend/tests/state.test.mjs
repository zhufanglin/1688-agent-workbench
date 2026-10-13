import test from 'node:test';
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';

test('model changes keep only supported dimensions, not silent resizing at submit',async()=>{
  assert.ok(existsSync(new URL('../src/state.js',import.meta.url)),'缺少创作状态模块');
  const {changeModel}=await import('../src/state.js');
  const changed=changeModel({size:'1440x1800'}, {id:'seedream-4-5',sizes:['2048x2048']});
  assert.equal(changed.size,'');
});
test('examples do not import product photos or submit jobs',async()=>{
  assert.ok(existsSync(new URL('../src/state.js',import.meta.url)));
  const {useExample,initialDraft}=await import('../src/state.js');
  const result=useExample(initialDraft(),{template_id:'creative-concept',skill_id:'social-post',brief:'cloud',size:'1440x1800'});
  assert.deepEqual(result.references,[]);assert.equal(result.asset_type,'auto');
});
test('edits carry original design and selected candidate',async()=>{
  assert.ok(existsSync(new URL('../src/state.js',import.meta.url)));
  const {editPayload}=await import('../src/state.js');
  const p=editPayload({id:'parent',request:{brief:'pig',references:[{file_id:'one'}],template_id:'hero-image'}},'output','改背景','new');
  assert.equal(p.parent_output_id,'output');assert.equal(p.template_id,'hero-image');assert.equal(p.ai_plan,false);
});
test('restored edited job becomes a clean ordinary draft',async()=>{
  const {draftFromJob}=await import('../src/state.js');
  assert.equal(typeof draftFromJob,'function');
  const draft=draftFromJob({request:{brief:'pig',request_id:'old',references:[],parent_id:'parent',parent_output_id:'output',edit_instruction:'OLD CHANGE'}});
  assert.equal(draft.parent_id,undefined);assert.equal(draft.edit_instruction,undefined);assert.equal(draft.request_id,undefined);
  assert.equal(draft.brief,'pig');
});

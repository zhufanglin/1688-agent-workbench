import test from 'node:test';
import assert from 'node:assert/strict';
import * as state from '../src/data/agentConversationState.js';
test('new plan does not hide earlier image tasks, including deleted plan messages',()=>{
 const messages=[{role:'assistant',content:{task_id:'new',structured:{asset_plan:{main_images:[{slot_key:'main-1'}]}}}}];
 const images=[{task_id:'old',slot_key:'main-1',prompt:'原图'}, {task_id:'old',slot_key:'main-1',prompt:'版本2'}, {task_id:'old',slot_key:'sku-1',prompt:'SKU'}];
 const groups=state.conversationAssetGroups(messages,images);
 assert.deepEqual(new Set(groups.map(g=>g.taskId)),new Set(['new','old']));
 const old=groups.find(g=>g.taskId==='old');
 assert.equal(old.plan.main_images.length,1);
 assert.equal(old.plan.sku_images.length,1);
});
test('repeated plan messages use latest plan once per task',()=>{
 const message=(purpose)=>({role:'assistant',content:{task_id:'t',structured:{asset_plan:{main_images:[{slot_key:'main-1',purpose}]}}}});
 const groups=state.conversationAssetGroups([message('old'),message('new')],[]);
 assert.equal(groups.length,1);assert.equal(groups[0].plan.main_images[0].purpose,'new');
});

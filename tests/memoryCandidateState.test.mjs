import test from 'node:test';
import assert from 'node:assert/strict';
import {reduceAgentTurn,stateFromAgentMessages} from '../src/data/agentConversationState.js';

test('read-only memory answers preserve current task and restored approval',()=>{
 const previous={activeTask:{id:'t1'},pendingConfirmation:{id:'c1'}};
 assert.deepEqual(reduceAgentTurn(previous,{assistant:{content:{type:'memory_query'}},task:null}),previous);
 const restored=stateFromAgentMessages([
  {role:'assistant',content:{type:'confirmation',task_id:'t1',task_status:'waiting_confirmation',confirmation:{id:'c1',status:'pending'}}},
  {role:'assistant',content:{type:'memory_query',text:'已保存风格'}}
 ]);
 assert.equal(restored.pendingConfirmation.id,'c1');
});

test('a memory candidate does not hide a pending business approval',()=>{
 const previous={activeTask:{id:'t1'},pendingConfirmation:{id:'c1'},currentStep:{step_key:'image'},agentActions:[{type:'approve'}]};
 const actual=reduceAgentTurn(previous,{assistant:{content:{type:'memory_candidate',memory_id:'m1'}},task:null,confirmation:null});
 assert.deepEqual(actual,previous);
 const restored=stateFromAgentMessages([
  {role:'assistant',content:{type:'confirmation',task_id:'t1',task_status:'waiting_confirmation',confirmation:{id:'c1',status:'pending'}}},
  {role:'assistant',content:{type:'memory_candidate',memory_id:'m1'}}
 ]);
 assert.equal(restored.activeTask.id,'t1');
 assert.equal(restored.pendingConfirmation.id,'c1');
});

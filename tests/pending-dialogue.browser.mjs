import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage({viewport:{width:390,height:844}});
 const confirmation={id:'cf',version:1,status:'pending',action_type:'provide_information',missing_fields:['capacity'],summary:'补充容量'};
 const task={id:'t1',status:'waiting_confirmation',state:{entities:{},current_step:null}};
 const base={task_id:'t1',task_status:task.status,structured:{agent_state:task.state},confirmation};
 let messages=[{id:'initial',role:'assistant',content:{...base,type:'question',text:'请补充容量'}}];
 let calls=0;
 await page.route('**/api/**',async route=>{
  const path=new URL(route.request().url()).pathname;
  assert.ok(!path.includes('/approve'));
  if(path.endsWith('/agent/messages')) {
   calls++;const body=route.request().postDataJSON();assert.equal(body.information,undefined);
   const user={id:'u',role:'user',content:{text:body.content}};
   const assistant={id:'a',role:'assistant',content:{...base,type:'chat',text:'当然可以，想聊什么？',dialogue_mode:'conversation'}};
   messages=[...messages,user,assistant];return route.fulfill({json:{user,assistant,task,confirmation,actions:[]}});
  }
  if(path==='/api/confirmations/cf')return route.fulfill({json:confirmation});
  if(path==='/api/tasks/t1')return route.fulfill({json:{...task,input:{agent_state:task.state}}});
  return route.fulfill({json:path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/conversations'?[{id:'c1',title:'讨论测试'}]:path==='/api/conversations/c1'?{id:'c1',title:'讨论测试',messages}:[]});
 });
 await page.goto('http://127.0.0.1:8131/#/agent');
 await page.getByLabel('容量',{exact:true}).waitFor();
 await page.getByLabel('容量',{exact:true}).fill('未提交500ml');
 const draft=page.getByRole('textbox',{name:'给 Agent 发送消息'});
 await draft.fill('先不做，聊一下');await page.getByRole('button',{name:'发送消息',exact:true}).click();
 await page.getByText('当然可以，想聊什么？',{exact:true}).waitFor();
 assert.equal(await page.getByLabel('容量',{exact:true}).isVisible(),false);
 await page.getByRole('button',{name:'返回任务',exact:true}).click();
 assert.equal(await page.getByLabel('容量',{exact:true}).inputValue(),'未提交500ml');
 await page.reload();await page.getByRole('button',{name:'返回任务',exact:true}).waitFor();
 assert.equal(await page.getByLabel('容量',{exact:true}).isVisible(),false);
 await draft.fill('保留草稿');await page.getByRole('button',{name:'返回任务',exact:true}).click();
 await page.getByLabel('容量',{exact:true}).waitFor();
 assert.equal(await draft.inputValue(),'保留草稿');assert.equal(calls,1);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 console.log('Conversation mode, reload, view-only return, preserved draft and mobile layout passed.');
} finally {await browser.close();}

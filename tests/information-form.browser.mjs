import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage({viewport:{width:390,height:844}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 let confirmation={id:'cf',version:1,status:'pending',action_type:'provide_information',missing_fields:['capacity','style'],summary:'请补充商品资料'};
 const task={id:'t1',status:'waiting_confirmation',state:{entities:{},current_step:null}};
 let messages=[{id:'initial',role:'assistant',content:{type:'question',text:'请补充资料',task_id:'t1',task_status:'waiting_confirmation',structured:{agent_state:task.state},confirmation}}];
 let calls=0;
 await page.route('**/api/**',async route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/agent/messages')){
   calls++;const body=route.request().postDataJSON();assert.match(body.content,/capacity.*500ml/);assert.doesNotMatch(body.content,/style/);
   assert.deepEqual(body.information,{confirmation_id:'cf',version:1,values:{capacity:'500ml'}});
   await new Promise(r=>setTimeout(r,400));
   if(calls===1)return route.fulfill({status:500,json:{error:{message:'模拟失败'}}});
   confirmation={...confirmation,version:2,missing_fields:['style']};
   const user={id:'u',role:'user',content:{text:body.content}},assistant={id:'a',role:'assistant',content:{type:'question',text:'仍需风格',task_id:'t1',task_status:'waiting_confirmation',structured:{agent_state:task.state},confirmation}};
   messages=[...messages,user,assistant];return route.fulfill({json:{user,assistant,task,confirmation,actions:[{type:'provide_information',confirmation_id:'cf',missing_fields:['style']}]}});
  }
  assert.ok(!path.includes('/approve'),'must not approve');
  if(path==='/api/confirmations/cf')return route.fulfill({json:confirmation});
  if(path==='/api/tasks/t1')return route.fulfill({json:{...task,input:{agent_state:task.state}}});
  const data=path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/conversations'?[{id:'c1',title:'补参测试'}]:path==='/api/conversations/c1'?{id:'c1',title:'补参测试',messages}:[];
  return route.fulfill({json:data});
 });
 await page.goto('http://127.0.0.1:8131/#/agent');
 await page.getByLabel('容量',{exact:true}).fill('500ml');
 const draft=page.getByRole('textbox',{name:'给 Agent 发送消息'});await draft.fill('保留我的下一条草稿');
 await page.getByRole('button',{name:'提交已填信息'}).click();
 await page.getByText('未提交成功，填写内容已保留。',{exact:true}).waitFor();
 assert.equal(await page.getByLabel('容量',{exact:true}).inputValue(),'500ml');
 await page.getByRole('button',{name:'提交已填信息'}).click();
 await page.getByText('仍需风格',{exact:true}).waitFor();
 assert.equal(await page.getByLabel('容量',{exact:true}).count(),0);
 assert.equal(await draft.inputValue(),'保留我的下一条草稿');
 await page.getByLabel('画面风格',{exact:true}).fill('自定义柔光');
 assert.equal(await page.getByLabel('画面风格',{exact:true}).inputValue(),'自定义柔光');
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 assert.deepEqual(errors,[]);console.log('Partial fields, failed form retention, composer draft, custom style and mobile layout passed (mock API).');
} finally {await browser.close();}

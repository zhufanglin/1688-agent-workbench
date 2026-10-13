import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage({viewport:{width:390,height:844}});
 const confirmation={id:'cf',version:1,status:'pending',action_type:'provide_information',missing_fields:['材质','容量','重量'],summary:'补参'};
 const state={entities:{material:'316',field_sources:{material:{kind:'memory',subject:'晨曦系列',version:3}},memory_sources:[{fields:{weight:'300g'}}]}};
 const messages=[{id:'m',role:'assistant',content:{type:'question',text:'请补充资料',task_id:'t',task_status:'waiting_confirmation',structured:{agent_state:state},confirmation}}];
 let submitted;
 await page.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/agent/messages')){submitted=route.request().postDataJSON();return route.fulfill({status:500,json:{error:{message:'模拟失败'}}});}
  return route.fulfill({json:path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/conversations'?[{id:'c',title:'预填'}]:path==='/api/conversations/c'?{id:'c',title:'预填',messages}:path==='/api/tasks/t'?{id:'t',status:'waiting_confirmation',input:{agent_state:state}}:path==='/api/confirmations/cf'?confirmation:[]});
 });
 await page.goto('http://127.0.0.1:8131/#/agent');
 await page.getByText(/经营记忆：晨曦系列/).waitFor();
 assert.equal(await page.getByLabel('材质',{exact:true}).inputValue(),'316');
 assert.equal(await page.getByLabel('容量',{exact:true}).inputValue(),'');
 assert.equal(await page.getByLabel('重量',{exact:true}).inputValue(),'');
 await page.getByLabel('材质',{exact:true}).fill('304');
 await page.getByLabel('容量',{exact:true}).fill('750ml');
 await page.getByRole('button',{name:'提交已填信息'}).click();
 await page.getByText('未提交成功，填写内容已保留。',{exact:true}).waitFor();
 assert.deepEqual(submitted.information.values,{'材质':'304','容量':'750ml'});
 assert.equal(await page.getByLabel('材质',{exact:true}).inputValue(),'304');
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 console.log('Memory source, editable alias prefill, SKU isolation and failed-submit retention passed.');
} finally {await browser.close();}

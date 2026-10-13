import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage(); const errors=[];page.on('pageerror',e=>errors.push(e.message));
 let messages=Array.from({length:20},(_,i)=>({id:`m${i}`,role:i%2?'assistant':'user',content:{type:'chat',text:`历史${i}。`+'长消息。'.repeat(35)}}));
 await page.route('**/api/**',async route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/agent/messages')){
   assert.deepEqual(route.request().postDataJSON().memory_refs,[{id:'memory1',version:2}]);
   const text=route.request().postDataJSON().content;
   await new Promise(r=>setTimeout(r,1800));
   if(text==='失败测试')return route.fulfill({status:500,json:{error:{message:'模拟失败'}}});
   const user={id:'new-user',role:'user',content:{text}};const assistant={id:'new-ai',role:'assistant',content:{type:'chat',text:'新回复'}};
   messages=[...messages,user,assistant];return route.fulfill({json:{user,assistant,task:null}});
  }
  const data=path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/memories'?[{id:'memory1',scope:'family',subject:'杯系列',version:2,status:'confirmed',fields:{style:'白底'},source:'手工确认'}]:path==='/api/conversations'?[{id:'c1',title:'动效测试'}]:path==='/api/conversations/c1'?{id:'c1',title:'动效测试',messages}:[];
  return route.fulfill({json:data});
 });
 await page.goto('http://127.0.0.1:8131/#/agent');
 const input=page.getByRole('textbox',{name:'给 Agent 发送消息'});await input.waitFor();
 await page.locator('.agent-memory-picker summary').click();
 await page.getByLabel('产品系列',{exact:true}).selectOption('memory1');
 await page.getByText('来源：手工确认',{exact:true}).waitFor();
 await page.locator('.agent-memory-picker summary').click();
 await input.fill('发送测试');await input.press('Enter');
 await page.getByText('正在发送…',{exact:true}).waitFor();
 const pendingBubble=await page.locator('[data-message-id^="pending-"]').elementHandle();
 assert.ok(pendingBubble);
 assert.equal(await input.inputValue(),'');assert.equal(await input.evaluate(e=>e===document.activeElement),true);
 await input.fill('下一条草稿');
 await page.locator('.agent-conversation-scroll').evaluate(e=>{e.scrollTop=0;e.dispatchEvent(new Event('scroll'));});
 await page.getByText('新回复',{exact:true}).waitFor();
 assert.equal(await pendingBubble.evaluate(element=>element.isConnected),true,'server acknowledgement must preserve the outgoing bubble');
 assert.equal(await input.inputValue(),'下一条草稿');
 await page.getByRole('button',{name:'有新消息 · 回到底部 ↓'}).waitFor();
 assert.ok(await page.locator('.agent-conversation-scroll').evaluate(e=>e.scrollTop<100));
 await page.getByRole('button',{name:'有新消息 · 回到底部 ↓'}).click();
 await input.fill('失败测试');await input.press('Enter');
 await page.getByText('模拟失败',{exact:false}).first().waitFor();
 assert.equal(await input.inputValue(),'失败测试');
 assert.deepEqual(errors,[]);
 console.log('Optimistic message, focus, next draft preservation, history scroll and failed draft recovery passed (fake API).');
}finally{await browser.close();}

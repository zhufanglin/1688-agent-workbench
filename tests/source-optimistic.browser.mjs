import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage(); let messages=[];
 await page.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/agent/messages')) {
   const user={id:'saved-user',role:'user',content:{text:'上传资料来源'}};
   const assistant={id:'reply',role:'assistant',content:{type:'chat',text:'完成回复'}};
   messages=[user,...Array.from({length:20},(_,i)=>({id:`later-${i}`,role:'assistant',content:{type:'chat',text:`后续记录 ${i}`}})),assistant];
   return route.fulfill({json:{user,assistant,task:null}});
  }
  const data=path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/conversations'?[{id:'c1',title:'来源对话'}]:path==='/api/conversations/c1'?{id:'c1',title:'来源对话',messages}:path==='/api/files'?[{id:'f1',original_name:'input.csv',source_conversations:[{id:'c1',title:'来源对话',message_id:'saved-user'}]}]:[];
  return route.fulfill({json:data});
 });
 await page.goto('http://127.0.0.1:8131/#/agent?conversation=c1');
 const input=page.getByRole('textbox',{name:'给 Agent 发送消息'});
 await input.fill('上传资料来源'); await input.press('Enter');
 await page.getByText('完成回复',{exact:true}).waitFor();
 await page.getByRole('button',{name:'资料库',exact:true}).click();
 await page.getByRole('link',{name:'来源对话',exact:true}).click();
 const source=page.locator('.agent-source-highlight'); await source.waitFor();
 assert.match(await source.getAttribute('data-message-id'),/^pending-/);
 assert.equal(await source.evaluate(el=>el===document.activeElement),true,'Source must receive focus even with an optimistic display key');
 const box=await source.boundingBox(); assert.ok(box.y>=0 && box.y<500);
 console.log('Source navigation resolves persisted message ID independently of optimistic UI key');
} finally {await browser.close();}

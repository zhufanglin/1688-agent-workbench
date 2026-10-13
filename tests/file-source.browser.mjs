import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage(); let empty=false;
 await page.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  const data=path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/conversations'?[{id:'c1',title:'来源对话'}]:path==='/api/conversations/c1'?{id:'c1',title:'来源对话',messages:[{id:'m1',role:'assistant',content:{text:'来源内容',type:'result',task_id:'t1'}},...Array.from({length:20},(_,i)=>({id:`later-${i}`,role:'user',content:{text:`后续消息 ${i}`}}))]}:path==='/api/files'?[{id:'f1',original_name:'test.jpg',mime_type:'image/jpeg',size_bytes:20,source_conversations:[{id:'c1',title:'来源对话',message_id:'m1'}],source_tasks:[{id:'t1',title:'首张主图'}],origin_kind:'generated_image',image_versions:[{image_call_id:'i1',version:2,review_status:'accepted'}],file_available:false}]:[];
  if (empty && path==='/api/conversations/c1') data.messages=[];
  return route.fulfill({json:data});
 });
 await page.goto('http://127.0.0.1:8131/#/agent?conversation=c1');
 for(let i=0;i<2;i++){
  await page.getByRole('button',{name:'资料库',exact:true}).click();
  await page.getByText('AI 生成图片 · 版本 2：已采用',{exact:true}).waitFor();
  assert.equal(await page.getByRole('link',{name:'下载 test.jpg'}).count(),0);
  assert.equal(await page.getByRole('link',{name:'首张主图',exact:true}).getAttribute('href'),'#/tasks?id=t1');
  await page.getByText('文件不可用，请核对存储',{exact:true}).waitFor();
  await page.getByRole('link',{name:'来源对话',exact:true}).click();
  await page.getByRole('textbox',{name:'给 Agent 发送消息'}).waitFor({timeout:4000});
  assert.equal(await page.getByText('来源内容',{exact:true}).count(),1);
  await page.locator('[data-message-id="m1"].agent-source-highlight').waitFor({timeout:4000});
  assert.match(page.url(), /message=m1/);
  const box=await page.locator('[data-message-id="m1"]').boundingBox();
  assert.ok(box.y>=0 && box.y<500, 'Source message must be scrolled into view');
 }
 await page.reload();
 await page.locator('[data-message-id="m1"].agent-source-highlight').waitFor({timeout:4000});
 await page.goto('http://127.0.0.1:8131/#/agent?conversation=c1&message=deleted');
 await page.getByText('来源消息已删除或不可用，文件与任务记录仍可单独查看。',{exact:true}).waitFor({timeout:4000});
 empty=true;
 await page.reload();
 await page.getByText('来源消息已删除或不可用，文件与任务记录仍可单独查看。',{exact:true}).waitFor({timeout:4000});
 console.log('File source returns to chat, including same URL repeated clicks; mock API only');
}finally{await browser.close();}

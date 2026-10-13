import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage(); let fail=false;
 await page.route('**/api/**', route=>{
  const path=new URL(route.request().url()).pathname;
  if(path.endsWith('/export')) return route.fulfill(fail ? {status:500,json:{error:{message:'归档失败'}}} : {status:200,headers:{'content-type':'text/markdown','content-disposition':"attachment; filename*=UTF-8''result.md"},body:'archived result'});
  const data=path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/conversations'?[{id:'c1',title:'导出对话'}]:path==='/api/conversations/c1'?{id:'c1',title:'导出对话',messages:[{id:'m1',role:'assistant',content:{text:'完成的结果',type:'result',task_id:'t1'}}]}:[];
  return route.fulfill({json:data});
 });
 await page.goto('http://127.0.0.1:8131/#/agent?conversation=c1');
 await page.getByRole('button',{name:'下载文本',exact:true}).waitFor({timeout:4000});
 const request=page.waitForRequest(r=>r.url().includes('/export') && r.method()==='POST');
 const download=page.waitForEvent('download');
 await page.getByRole('button',{name:'下载文本',exact:true}).click({timeout:4000});
 await request;
 assert.equal((await download).suggestedFilename(),'result.md');
 await page.getByText('已归档到资料库，并开始下载。',{exact:true}).waitFor();
 fail=true;
 await page.getByRole('button',{name:'下载表格',exact:true}).click();
 await page.getByText('归档失败，请重试或在资料库核对。',{exact:true}).waitFor();
 console.log('Export archives via POST, downloads a file, and reports failure; mock API only');
} finally {await browser.close();}

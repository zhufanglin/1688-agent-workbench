import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {initialDraft} from '../src/state.js';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage();
const job={id:'busy-job',approved_at:new Date(Date.now()-65000).toISOString(),status:'generating',revision:1,request:{...initialDraft(),brief:'原任务需求',request_id:'old'},compiled:{selection:{template_id:'infographic',skill_id:'main-image'},prompt:'test'},outputs:[],created_at:new Date().toISOString()};
let approvals=0,prepared;
await page.addInitScript(()=>localStorage.setItem('creative-studio.active-job','busy-job'));
await page.route('**/api/jobs**',async route=>{
 const req=route.request(),url=new URL(req.url());
 if(req.method()==='POST'){
  if(url.pathname.endsWith('/approve')){approvals++;return route.fulfill({json:job});}
  prepared=req.postDataJSON();return route.fulfill({json:{...job,id:'next-job',status:'awaiting_approval',request:prepared}});
 }
 return route.fulfill({json:url.pathname==='/api/jobs'?{items:[job],next_cursor:null}:job});
});
await page.route('**/api/files',route=>route.fulfill({json:{id:'a'.repeat(32),url:'/examples/pig-cloud.png',name:'ref.png'}}));
try {
 await page.goto('http://127.0.0.1:8142');await page.getByLabel('你想做一张什么图？').waitFor();
 assert.equal(await page.locator('#brief').isEnabled(),true,'draft editable while generating');
 assert.match(await page.locator('.canvas-toolbar .job-time').textContent(),/已等待 1分/);
 await page.setViewportSize({width:390,height:844});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'mobile background status fits');
 await page.setViewportSize({width:1440,height:1000});
 await page.locator('#brief').fill('下一张需求');
 await page.getByRole('button',{name:'查看运行任务：原任务需求',exact:true}).click();
 assert.equal(await page.locator('#brief').inputValue(),'下一张需求','switching the canvas keeps the draft');
 assert.equal(await page.locator('.running-task-card').count(),1);
 await page.locator('input[type=file]').setInputFiles('public/examples/pig-cloud.png');await page.locator('.reference').waitFor();
 await page.getByRole('button',{name:/模板库/}).click();await page.locator('.library-card').first().click();
 await page.locator('.generate-button').click();await page.getByRole('dialog',{name:'确认这次创作'}).waitFor();
 assert.equal(prepared.brief,'下一张需求');assert.equal(job.request.brief,'原任务需求');assert.equal(approvals,0);
 await page.getByRole('button',{name:'返回调整'}).click();
 await page.getByRole('button',{name:'新创作',exact:true}).click();assert.equal(await page.locator('#brief').inputValue(),'');
 await page.getByRole('button',{name:'创作记录',exact:true}).click();await page.locator('.history-entry>button:first-child').click();
 assert.equal(await page.locator('#brief').inputValue(),'原任务需求');assert.equal(await page.locator('#brief').isEnabled(),true);
 console.log('Generating: draft, upload, templates, next preparation, new creation and history passed; no paid calls.');
} finally {await browser.close();}

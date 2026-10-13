import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {initialDraft} from '../src/state.js';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage();let deletes=0;
let jobs=['one','two','running'].map(id=>({id,status:id==='running'?'generating':'awaiting_approval',revision:1,request:{...initialDraft(),brief:id},compiled:{selection:{template_id:'infographic',skill_id:'main-image'},prompt:'test'},outputs:[],created_at:new Date().toISOString()}));
await page.route('**/api/jobs**',route=>{
 if(route.request().method()==='DELETE'){deletes++;jobs=jobs.filter(j=>!route.request().url().endsWith('/'+j.id));return route.fulfill({json:{deleted:true}});}
 return route.fulfill({json:{items:jobs,next_cursor:null}});
});
try{
 await page.goto('http://127.0.0.1:8142');await page.getByRole('button',{name:'创作记录',exact:true}).click();
 await page.getByRole('button',{name:'删除记录：one',exact:true}).click();
 await page.getByRole('button',{name:'取消',exact:true}).click();assert.equal(deletes,0);
 await page.getByRole('button',{name:'删除记录：one',exact:true}).click();await page.getByRole('button',{name:'确认删除',exact:true}).click();
 await page.getByRole('button',{name:'删除记录：one',exact:true}).waitFor({state:'detached'});
 assert.equal(await page.locator('.history-entry').count(),2);assert.equal(deletes,1);
 assert.equal(await page.getByRole('button',{name:'删除记录：running',exact:true}).isDisabled(),true);
 await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 console.log('Single deletion, cancel, remaining records, running protection and mobile passed (mock records).');
}finally{await browser.close();}

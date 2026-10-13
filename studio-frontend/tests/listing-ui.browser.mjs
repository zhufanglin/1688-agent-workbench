import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const b=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const p=await b.newPage({viewport:{width:1440,height:1000}});const errors=[];let writes=0;p.on('pageerror',e=>errors.push(e.message));p.on('request',r=>{if(r.method()==='POST')writes++;});
try{
 await p.goto('http://127.0.0.1:8131/#/listing');await p.locator('.listing-task-card').first().waitFor();
 await p.locator('.listing-execution-panel').waitFor();
 assert.equal(await p.locator('.listing-demo-section').getAttribute('open'),null);
 const cards=p.locator('.listing-task-card');if(await cards.count()>1){await cards.nth(1).click();assert.equal(await cards.nth(1).getAttribute('aria-pressed'),'true');}
 await p.screenshot({path:'verification/listing-after.png',fullPage:true});
 await p.getByRole('button',{name:'上传商品资料',exact:true}).click();await p.getByLabel('商品编号（内部）').waitFor();
 await p.getByLabel('商品编号（内部）').fill('仅界面验收');await p.getByRole('button',{name:'收起',exact:true}).click();
 await p.locator('.listing-demo-section>summary').click();await p.locator('[data-od-id="create-listing-batch"]').click();await p.getByRole('dialog').waitFor();await p.getByRole('button',{name:'取消',exact:true}).click();
 await p.locator('.listing-demo-section>summary').click();
 await p.setViewportSize({width:390,height:844});await p.screenshot({path:'verification/listing-mobile.png',fullPage:true});assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 await p.getByRole('button',{name:'上传商品资料',exact:true}).click();assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 assert.deepEqual(errors,[]);assert.equal(writes,0);console.log('Task selection, upload form, demo modal, mobile and no platform writes passed.');
}finally{await b.close();}

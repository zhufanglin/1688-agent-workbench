import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage({viewport:{width:1440,height:1000}});let writes=0;
page.on('request',r=>{if(r.method()==='POST')writes++;});
try{
 await page.goto('http://127.0.0.1:8142/');await page.locator('.example-card').nth(5).waitFor();assert.equal(await page.locator('.example-card').count(),6);
 for(const img of await page.locator('.example-image>img').all()){await img.scrollIntoViewIfNeeded();await img.evaluate(e=>e.decode());}
 await page.screenshot({path:'verification/six-examples.png',fullPage:true});
 await page.locator('.example-card').filter({hasText:'软乎乎的小猪日常'}).click();
 assert.equal(await page.locator('.size-note').textContent().then(t=>t.includes('2048')),true);
 assert.equal(await page.locator('.reference').count(),0);assert.equal(writes,0);
 await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 console.log('Six real examples load; original model/size reused, no reference imports or paid requests; mobile fits.');
}finally{await browser.close();}

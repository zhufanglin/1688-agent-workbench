import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage({viewport:{width:1440,height:1000}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
try{
 await page.goto('http://127.0.0.1:8142');await page.getByRole('heading',{name:'从一张商品图开始'}).waitFor();
 await page.getByRole('button',{name:/模板库/}).click();
 assert.equal(await page.getByRole('dialog').evaluate(e=>getComputedStyle(e).animationDuration),'0.2s');
 await page.keyboard.press('Escape');
 await page.locator('[data-modal-closing=true]').waitFor();
 await page.getByRole('dialog').waitFor({state:'detached'});
 assert.match(await page.locator(':focus').textContent(),/模板库/);
 await page.getByRole('button',{name:'收起制作选项'}).click();
 await page.waitForTimeout(260);assert.equal(await page.locator('.options-panel').evaluate(e=>getComputedStyle(e).visibility),'hidden');
 await page.getByRole('button',{name:'展开制作选项'}).click();await page.waitForTimeout(260);
 assert.equal(await page.locator('.options-panel').evaluate(e=>getComputedStyle(e).opacity),'1');
 await page.emulateMedia({reducedMotion:'reduce'});
 await page.getByRole('button',{name:/模板库/}).click();
 assert.equal(await page.getByRole('dialog').evaluate(e=>getComputedStyle(e).animationName),'none');
 await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'detached'});
 await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 assert.deepEqual(errors,[]);console.log('Motion: modal enter/exit, focus return, sidebar transition, reduced motion, mobile passed.');
}finally{await browser.close();}

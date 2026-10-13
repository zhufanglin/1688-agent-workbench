import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage();
try{
 await page.goto('http://127.0.0.1:8142/');
 const selector=page.getByRole('button',{name:'搭配设计技能',exact:true});await selector.waitFor();
 assert.equal(await selector.getAttribute('aria-expanded'),'false');assert.equal(await page.locator('.skill-list').count(),0);assert.equal(await page.locator('.quick-templates').count(),0);
 await selector.click();await page.locator('.skill-option').filter({hasText:'社媒内容'}).click();
 assert.equal(await selector.getAttribute('aria-expanded'),'false');assert.match(await selector.textContent(),/社媒内容/);
 await selector.click();await page.getByLabel('画面类型',{exact:true}).selectOption('concept');assert.equal(await selector.getAttribute('aria-expanded'),'false');
 const template=page.getByRole('button',{name:'选择场景模板',exact:true});await template.click();await page.locator('.library-card').filter({hasText:'创意概念'}).click();await page.getByRole('dialog').waitFor({state:'detached'});assert.match(await template.textContent(),/创意概念/);
 await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 console.log('Collapsed defaults, current selections, expand/select/collapse, subtype and mobile passed.');
}finally{await browser.close();}

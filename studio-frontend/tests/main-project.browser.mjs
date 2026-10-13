import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import {writeFile} from 'node:fs/promises';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage({viewport:{width:1440,height:1050}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
try {
 await page.goto('http://127.0.0.1:8131/#/dashboard');
 await page.locator('[data-od-id="nav-studio"]').click();
 await page.waitForURL('http://127.0.0.1:8142/');
 await page.getByRole('heading',{name:'从一张商品图开始'}).waitFor();
 assert.equal(await page.locator('iframe').count(),0);
 assert.match(await page.locator(':root').evaluate(el=>getComputedStyle(el).getPropertyValue('--green')),/(?:0\.5034|50\.34%)/);
 await page.screenshot({path:'verification/main-project-desktop.png',fullPage:true});
 await page.getByRole('button',{name:/模板库/}).click();
 assert.equal(await page.locator('.library-card').count(),25);await page.keyboard.press('Escape');
 await page.getByRole('link',{name:'返回主界面'}).click();
 await page.locator('[data-od-id="nav-creation"]').click();
 await page.locator('.ai-sidebar a[title="电商创作台"]').click();
 await page.waitForURL('http://127.0.0.1:8142/');
 await page.goto('http://127.0.0.1:8131/#/creative-studio');
 await page.waitForURL('http://127.0.0.1:8142/');
 await page.getByRole('heading',{name:'从一张商品图开始'}).waitFor();
 await page.setViewportSize({width:390,height:844});
 await page.screenshot({path:'verification/main-project-mobile.png',fullPage:true});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 assert.deepEqual(errors,[]);
 await writeFile('verification/main-project.json',JSON.stringify({passed:true,checks:['主导航直达独立页面','主项目蓝色令牌','25模板加载','返回主项目及聊天入口','旧模块重定向','390px无横向溢出'],pageErrors:errors,paidCalls:0},null,2));
 console.log('Standalone navigation and blue theme: 6 checks passed.');
} finally {await browser.close();}

